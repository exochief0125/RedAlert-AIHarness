"""Headless MO room, faction and construction-lifecycle checks."""
from io import BytesIO, StringIO
from collections import Counter
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from production import BotPlayer
from player_priority import Priority
from super_build import SuperBuild, PATHS
import upgrade_slots
from upgrade_slots import mo_rules


def room(mode='SWAll',mission=False,settings='',extra=''):
    mo_rules()  # cache the real game rules before supplying the in-memory room
    root = Path(upgrade_slots.__file__).resolve().parents[1]
    code = (root/'Client/INI/Game Options'/(mode+'.ini')).read_text(encoding='utf-8-sig')
    def read(path,*args,**kw):
        return {'spawn.ini':StringIO('[Settings]\nTechLevel=10\n'+settings),
                'spawnmap.ini':StringIO(code+'\n'+extra),
                'mission.json':BytesIO(b'{"scenario":"coop"}' if mission else b'{"skirmish":true}')}[path.name]
    with patch.object(Path,'open',read):
        return SuperBuild(root)


def building(i,t,**kw):
    return dict(dict(id=i,type=t,hp=1000,side=0,kind=3,cell=[80+i,80]),**kw)


def state(own,offers):
    return dict(frame=100,session='test',house=1,seat='ally',
                bot=dict(active=True,slot=2,domains=15,human_house=0),
                money=30000,power=[1500,200],superweapons=[],factories={},
                objects=[building(i,t) for i,t in enumerate(own,1)],
                buildable=[dict(type=t,kind=3,lane='Building') for t in offers])


class SuperTests(unittest.TestCase):
    def setUp(self):
        self.player = BotPlayer()

    def request(self,b,s,t):
        self.assertEqual(b.advance(s,self.player),[dict(op='queue',product=t,units=[])],b.status)
        self.assertEqual(b.locked,{'Building'})
        self.assertEqual(self.player.placement.plans['Building'][0],t)

    def test_intact_generators_at_zero_output_dont_trigger_generator_spam(self):
        b=room()
        s=state(['YACNST','YAPOWR','YAPOWR'],['YAPOWR'])
        s['power']=[580,180]
        b.advance(s,self.player)
        s.update(frame=108,power=[0,180])
        self.assertFalse(b.advance(s,self.player))
        self.assertTrue(b.blackout)
        self.assertFalse(b.steer(s,[dict(op='queue',product='YAPOWR')]))
        s['frame']=2050
        b.advance(s,self.player)
        self.assertFalse(b.blackout)
        s.update(frame=2060,power=[580,180])
        b.advance(s,self.player)
        s['objects'].pop()
        s.update(frame=2072,power=[0,180])
        b.advance(s,self.player)
        self.assertFalse(b.blackout)

    def test_real_launcher_mapcode_all_minor_none_and_fake(self):
        for yard,(main,minor,*_) in PATHS.items():
            with self.subTest(yard=yard):
                s = state([yard],[minor,main,'YAPPXT'])
                self.request(room(),s,main)
                self.request(room('SWMinor'),s,minor)
                self.assertFalse(room('SWNone').advance(s,self.player))
                self.assertFalse(room(settings='SuperWeapons=no').advance(s,self.player))
                self.assertFalse(room(settings='TechLevel=9').advance(s,self.player))
                self.assertFalse(room().advance(state([yard],['YAPPXT']),self.player))

    def test_full_tech_paths_follow_each_subfaction(self):
        for yard,ref,plant,steps in [
            ('GACNST','GAREFN','GAWEAP',('GAAIRC',branch,'GATECH'))
                for branch in ('GAMERC','GASCEA','GASCPF')
        ]+[
            ('NACNST','NAREFN','NAWEAP',('NARADR',branch))
                for branch in ('NATECHR','NATECHC','NATEK')
        ]+[
            ('YACNST','YARIREFN','YAWEAP',('YAPSIS','YATECH',branch))
                for branch in ('YAPVLT','YACVLT','YAGVLT')
        ]+[
            ('FACNST','FAREFN','FAWEAP',('FANANO','FACYBR','FACLDP',branch))
                for branch in ('FANANO_B','FACYBR_B','FACLDP_B')
        ]:
            with self.subTest(steps=steps):
                b = room()
                have = [yard,ref,plant]
                for i,t in enumerate((*steps,PATHS[yard][0])):
                    s = state(have,[t])
                    s['frame'] += i*300
                    self.request(b,s,t)
                    have.append(t)

    def test_missions_only_use_real_offers_and_no_early_tech_rush(self):
        s = state(['YACNST','YARIREFN','YAWEAP'],['YATECH','YAPSIS'])
        self.assertFalse(room(mission=True).advance(s,self.player))
        # Disabling superweapons must not remove the regular military tree.
        self.request(room('SWNone'),s,'YAPSIS')
        self.assertFalse(room().advance(state(['YACNST'],['YAPSIS']),self.player))
        self.request(room(mission=True),state(['YACNST'],['YAPPET']),'YAPPET')

    def test_restore_lost_last_producer_before_weapon(self):
        b=room()
        opening=state(['YACNST','YABRCK','YAWEAP'],['YABRCK','YAWEAP'])
        self.assertFalse(b.advance(opening,self.player))
        lost=state(['YACNST','YAWEAP'],['YABRCK','YAPPET'])
        lost['frame']+=80
        self.assertFalse(b.advance(lost,self.player,{'Building'}))
        self.request(b,lost,'YABRCK')
        self.assertFalse(b.advance(lost,self.player))
        another=state(['YACNST'],['YABRCK'])
        another['session']='new'
        self.assertFalse(b.advance(another,self.player))

    def test_already_installed_upgrade_is_not_a_new_build_offer(self):
        s = state(['YACNST','YATECH','YAPSIS'],['YACVLT','YAPVLT','YAGVLT'])
        s['objects'][1]['upgrades'] = ['YACVLT']
        self.assertFalse(room().advance(s,self.player))

    def test_priority_and_tactical_order_interlock(self):
        s=state(['YACNST'],['YAPPET','YAPOWR','YAGNTC'])
        s['buildable'].append(dict(type='DUNE',kind=0,lane='Infantry'))
        p=Priority(None)
        b=room()
        self.request(b,s,'YAPPET')
        actions=[dict(op='cancel',product='YAPPET'),dict(op='queue',product='YAPOWR'),
                 dict(op='queue',product='DUNE',count=5)]
        keep,errors=p.protect(s,s,self.player,actions,b.locked)
        self.assertEqual(keep,actions[-1:])
        self.assertEqual(len(errors),2)
        s['factories']['Building']=dict(type='YAPPET',progress=10,queued=1,ready=False,sites=[])
        p.receive(1,'造一个YAPOWR',s)
        self.assertEqual(p.advance(s,self.player),[dict(op='cancel',product='YAPPET',units=[])])
        self.assertFalse(b.advance(s,self.player,p.locked))
        self.assertFalse(b.locked)

    def test_queue_gap_ready_placement_and_ownership(self):
        b = room()
        s = state(['YACNST'],['YAPPET','YAGNTC'])
        self.request(b,s,'YAPPET')
        s['frame'] += 48
        self.assertFalse(b.advance(s,self.player))
        s['factories']['Building'] = dict(type='YAPPET',queued=1,ready=False,sites=[])
        s['frame'] += 150
        self.assertFalse(b.advance(s,self.player))
        self.assertFalse(self.player.advance(s))
        s['factories']['Building'].update(ready=True,sites=[[83,84]])
        self.assertFalse(b.advance(s,self.player))
        self.assertEqual(self.player.advance(s),[dict(op='place',product='YAPPET',cell=[83,84],units=[])])
        s['factories'].clear()
        s['frame'] += 8
        self.assertFalse(b.advance(s,self.player))
        s['objects'].append(building(2,'YAPPET'))
        self.request(b,s,'YAGNTC')
        s['objects'].append(building(3,'YAGNTC'))
        s['frame'] += 100
        self.assertFalse(b.advance(s,self.player))

    def test_ownership_shared_and_cooldown_are_distinct(self):
        for yard,(main,minor,*_) in PATHS.items():
            with self.subTest(yard=yard):
                s = state([yard],[main,minor])
                s['objects'].append(building(5,main,side=1))
                self.request(room(),s,main)
                s['objects'].append(building(6,main,constructing=True,hp=0))
                self.request(room(),s,minor)
                s['objects'].pop()
                s['superweapons'] = [dict(type=mo_rules()[t.lower()]['superweapon'].upper(),ready=0,charge=16)
                                     for t in (main,minor)]
                self.assertFalse(room().advance(s,self.player))

    def test_power_first_even_with_existing_generators(self):
        b = room()
        s = state(['YACNST','YAPOWR'],['YAPPET','YAPOWR'])
        s['power'] = [2560,2365]
        self.request(b,s,'YAPOWR')
        s['frame'] += 8
        self.assertFalse(b.advance(s,self.player))
        s['objects'].append(building(3,'YAPOWR',constructing=True))
        self.assertFalse(b.advance(s,self.player))
        s['objects'][-1].update(constructing=False)
        s['power'] = [2710,2365]
        self.request(b,s,'YAPOWR')
        s['objects'].append(building(4,'YAPOWR'))
        s['power'] = [2860,2365]
        self.request(b,s,'YAPPET')

    def test_explicit_tasks_money_other_orders_and_recovery(self):
        b = room()
        s = state(['NACNST'],['NAMISL'])
        for changes in (dict(money=4999),dict(locked=True),dict(defeated=True),
                        dict(reserved_buildings=['NAMISL']),dict(_player_reserve=2000),
                        dict(factories={'Building':dict(type='NAWEAP',ready=0)})):
            self.assertFalse(b.advance(dict(s,**changes),self.player))
            self.assertFalse(b.locked)
        self.assertFalse(b.advance(s,self.player,blocked={'Building'}))
        self.request(b,s,'NAMISL')
        s['frame'] += 96
        self.request(b,s,'NAMISL')


def replay(wd,cutoff,target):
    """Independent counterfactuals, not consecutive orders or proof of execution."""
    rules = mo_rules()
    kinds = set(rules['buildingtypes'].values())
    b = SuperBuild(wd)
    counts = Counter()
    picks = Counter()
    first = {}
    with (wd/'observations.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            p = row['packet']
            if p['帧']>cutoff:
                continue
            counts['snapshots']+=1
            if p['我方数量'].get(target):
                counts['already_owned']+=1
                continue
            offers = p['当前操作'].get('可新建建筑及价格',{}).get('建筑',{})
            if target not in offers or p['工厂和可放位置'].get('Building'):
                continue
            counts['offered_idle']+=1
            own = [t for t,n in p['我方数量'].items() if t.lower() in kinds for _ in range(n)]
            s = state(own,offers)
            # Give each recorded opportunity a fresh queue history. No action
            # from these replays was submitted to the original simulation.
            s.update(session=str(counts['snapshots']),frame=p['帧'],money=p['资金'],
                     power=p['电力产耗'],superweapons=p.get('超武',[]),
                     factories=p['工厂和可放位置'])
            for spec in s['buildable']:
                spec['cost'] = offers[spec['type']]
            for host,summary in p.get('建筑升级',{}).items():
                parts = [t for t,n in summary['已安装'].items() for _ in range(n)]
                for u,t in zip((u for u in s['objects'] if u['type']==host),parts):
                    u['upgrades'] = [t]
            orders = b.advance(s,BotPlayer())
            chosen = orders[0]['product'] if orders else 'wait'
            picks[chosen]+=1
            if (s['money']>=offers[target] and
                    s['power'][0]-s['power'][1]>=-int(rules[target.lower()]['power'])):
                counts['funded_powered']+=1
                if chosen==target:
                    counts['would_queue_target']+=1
                if not first:
                    first = dict(frame=s['frame'],money=s['money'],power=s['power'],proposed=chosen)
    print(json.dumps(dict(skirmish=b.skirmish,tech=b.level,enabled=b._allowed(target) and not b.disabled,
                          target=target,counts=counts,proposals=picks,first=first),ensure_ascii=False))


class SustainedDemand(unittest.TestCase):
    """Normal seat observations only. A shrink in standing forces is not a kill count."""
    def setUp(self):
        self.player=BotPlayer()

    def scenario(self,army='NACNST',line='Vehicle',t='EMPR',n=2):
        from super_build import FOUNDATION
        barracks,refinery,factory=FOUNDATION[army]
        producer=barracks if line=='Infantry' else factory
        tech=PATHS[army][3][1][0]
        s=state([army,barracks,refinery,factory,tech]+[producer]*(n-1),[producer])
        s.update(frame=31928,money=120000,power=[4210,1800],commitments=[],
                 forces={'近期敌兵车空':[16,9,7],'基地附近未编入主力':10},
                 factories={line:dict(type=t,queued=3,progress=0)},_doctrine={'capacity':line})
        return s

    def observe(self,b,s,moving=True):
        """Watch real queue progress while the construction lane is occupied."""
        s['factories']['Building']=dict(type='NANRCT',ready=0)
        for i in range(12):
            for line in ('Infantry','Vehicle'):
                if moving and line in s['factories']:
                    s['factories'][line]['progress']=(17*i)%100
            self.assertFalse(b.advance(s,self.player))
            s['frame']+=80
        del s['factories']['Building']

    def request(self,b,s,blocked=()):
        return [a['product'] for a in b.advance(s,self.player,blocked)]

    def test_large_wallet_can_turn_real_armor_backlog_into_capacity(self):
        s=self.scenario(n=4)
        s.update(starting_factor=10,forces={'近期敌兵车空':[2,0,0],'基地附近未编入主力':48})
        s['objects']+=[building(i,'SHK',kind=0) for i in range(161,209)]
        b=room()
        self.observe(b,s)
        self.assertFalse(self.request(b,dict(s,starting_factor=1)))
        self.assertFalse(self.request(b,dict(s,traffic={'拥堵点数':1})))
        self.assertFalse(self.request(b,dict(s,_doctrine={'capacity':'hold'})))
        self.assertEqual(self.request(b,s),['NAWEAP'])

    def test_funded_base_can_lose_a_captured_reactor_without_stalling_the_next_project(self):
        s=self.scenario(army='GACNST')
        s['objects'].extend([building(75,'CANRCT'),building(76,'GAAIRC')])
        s['buildable']=[dict(type=t,lane='Building',kind=3,cost=800) for t in ('GAPOWR','GAWEAT')]
        s['power']=[2460,1350]
        self.assertEqual(self.request(room(),s),['GAPOWR'])
        s['power']=[2960,1350]
        self.assertEqual(self.request(room(),s),['GAWEAT'])
        s['power']=[2460,1350]
        s['objects'][-2]['shared']=True
        self.assertEqual(self.request(room(),s),['GAWEAT'])

    def test_funded_independent_lines_require_an_actual_side_bar_entry(self):
        for yard,unlock in [('YACNST','YAAIRF'),('NACNST','NAPRIS'),('NACNST','NAAIR'),('GACNST','GAAIRC')]:
            s=self.scenario(army=yard)
            s.update(starting_factor=10)
            b=room()
            self.assertFalse(self.request(b,s))
            s['buildable'].append(dict(type=unlock,lane='Building',kind=3,cost=1200))
            self.assertEqual(self.request(b,s),[unlock])

    def test_upriver_china_saturates_two_barracks_without_kill_events(self):
        s=self.scenario(line='Infantry',t='DESOR')
        b=room()
        s['objects']+=[building(i,'DESOR',kind=0) for i in range(151,174)]
        self.observe(b,s)
        del s['objects'][-17:]
        self.assertEqual(s['frame'],32888)
        self.assertEqual(self.request(b,s),['NAHAND'])
        self.assertFalse(b.losses)
        self.assertIn('在场较峰值少17',b.status)
        self.assertIn('每步省1帧',b.status)
        self.assertEqual(self.player.placement.plans['Building'],('NAHAND','就近'))

    def test_extra_vehicle_output_for_each_faction_and_vehicle_first_when_both_busy(self):
        for yard,t,plant in [('GACNST','MTNK','GAWEAP'),('NACNST','EMPR','NAWEAP'),
                             ('YACNST','BASIL','YAWEAP'),('FACNST','SHRAY','FAWEAP')]:
            with self.subTest(yard=yard):
                b=room()
                s=self.scenario(yard,t=t)
                self.observe(b,s)
                self.assertEqual(self.request(b,s),[plant],b.industry)
        b=room()
        s=self.scenario()
        s['objects'].append(building(90,'NAHAND'))
        s['buildable'].append(dict(type='NAHAND',lane='Building',kind=3,cost=500))
        s['factories']['Infantry']=dict(type='DESOR',queued=3,progress=0)
        s['_doctrine']={}
        self.observe(b,s)
        self.assertEqual(self.request(b,s),['NAWEAP'])

    def test_quantization_and_unit_override(self):
        b=room()
        self.assertEqual(float(mo_rules()['general']['multiplefactory']),.85)
        self.assertEqual(float(mo_rules()['empr']['buildtime.multiplefactory']),.9)
        self.assertEqual(b._step_gain({},'Vehicle','EMPR',2,.9),2)
        for t in ('FLAKT','E2','GGI','HARP'):
            for n in (1,2):
                s=self.scenario(line='Infantry',t=t,n=n)
                b=room()
                self.observe(b,s)
                self.assertFalse(self.request(b,s),t)
                self.assertIn('节拍',b.industry['兵营'])
        b=room()
        s=self.scenario(t='CNTR')
        self.observe(b,s)
        self.assertFalse(self.request(b,s))

    def test_pause_jams_power_player_commitments_and_large_reserves(self):
        b=room()
        s=self.scenario()
        self.observe(b,s)
        for change in (dict(_player_active=True),dict(_player_reserve=1000),
                       dict(_model_ready=True),dict(_doctrine={'capacity':'hold'}),
                       dict(_doctrine={'capacity':'Infantry'}),dict(_doctrine={'regroup':True}),
                       dict(traffic={'拥堵点数':1}),dict(traffic={'建筑占主出口的厂ID':[4]}),
                       dict(traffic={'主要堵点':[{'厂':['车厂',4],'出口区停驻':3}]}),
                       dict(parallel_feedback={'近600帧出厂失败次数':1}),dict(power=[200,180]),
                       dict(power=[50,100]),dict(money=21000),dict(_outpost_reserve=110000),
                       dict(commitments=[dict(balance=100000,tail=[['EMPR',2000]])]),
                       dict(forces={'近期敌兵车空':[1,2,3]}),
                       dict(forces={'近期敌兵车空':[20,8,4],'暂缓常规补兵':'出口拥堵'}),
                       dict(forces={'近期敌兵车空':[20,8,4],'基地附近未编入主力':80}),
                       dict(factories={'Vehicle':dict(type='EMPR',queued=6,paused=1)}),
                       dict(factories={'Vehicle':dict(type='HARV',queued=6)})):
            self.assertFalse(self.request(b,dict(s,**change)),change)
        self.assertFalse(self.request(b,s,{'Vehicle'}))
        self.player.tail={'Vehicle':[('EMPR',55)]}
        self.assertFalse(self.request(b,s))

    def test_lone_snapshot_stall_or_rare_backlog_never_qualify(self):
        b=room()
        s=self.scenario()
        self.assertFalse(self.request(b,s))
        self.observe(b,s,False)
        self.assertFalse(self.request(b,s))
        s['factories']['Vehicle']['queued']=1
        self.observe(b,s)
        s['factories']['Vehicle']['queued']=3
        self.assertFalse(self.request(b,s))
        self.observe(b,s)
        self.assertTrue(self.request(b,s))
        s.update(session='restart',frame=100)
        self.assertFalse(self.request(b,s))

    def test_tech_and_weapons_precede_more_factories(self):
        for t in ('NARADR','NAMISL','NAIRON'):
            b=room()
            s=self.scenario()
            self.observe(b,s)
            s['buildable'].append(dict(type=t,kind=3,lane='Building'))
            self.assertEqual(self.request(b,s),[t])

    def test_real_readback_cooldown_and_hard_ceiling(self):
        b=room()
        s=self.scenario()
        self.observe(b,s)
        self.assertEqual(self.request(b,s),['NAWEAP'])
        s['objects'].append(building(95,'NAWEAP'))
        s['frame']+=48
        self.assertFalse(self.request(b,s))
        self.assertIn('观察',b.industry['车厂'])
        self.observe(b,s)
        self.assertEqual(self.request(b,s),['NAWEAP'])
        s['objects'].append(building(96,'NAWEAP'))
        self.observe(b,s)
        self.assertFalse(self.request(b,s))
        self.assertIn('四座',b.industry['车厂'])


if __name__=='__main__':
    if len(sys.argv)==5 and sys.argv[1]=='--replay':
        replay(Path(sys.argv[2]),int(sys.argv[3]),sys.argv[4].upper())
    else:
        unittest.main()
