"""Adaptive production and skirmish mailbox tests. No model or game required."""
from collections import Counter
import json
import unittest
from unittest.mock import patch

from field_command import FieldCommand
from force_plan import ForcePlan,building_hit
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from strategy_lane import brief
from unit_roles import profile
import test_priority_driver as driver
from test_strike_wave import GRID,HOME,GOAL,obj


def seat():
    offers=[]
    for kind,line,codes in [(0,'Infantry','INIT HARP DUNE SCRG YURI YENGINEER YDOG'),
                            (1,'Vehicle','QTNK YTNK STING TRIKE COYO SCAV PLAG BASIL DISK PCV DRIL YMIN')]:
        offers.extend(dict(type=t,kind=kind,lane=line,cost=profile(t).cost) for t in codes.split())
    return dict(session='test',house=1,seat='ally',frame=200,money=500000,power=[3000,2000],
                bot=dict(active=True,slot=2,domains=15,human_house=0),
                objects=[obj(1,'YACNST',3,HOME),obj(2,'YARIREFN',3,HOME)],
                buildable=offers,factories={},commitments=[],survey={})


def order(t,n=50):
    return dict(op='queue',count=n,product=t)


def snow():
    """Epsilon branch actually offered on Snow Snow Snow, frame 55920."""
    s=seat()
    s['buildable']=[]
    for kind,line,codes in [
        (0,'Infantry','INIT HARP YENGINEER YDOG KAOS BRUTE YURIPR DUNE INTRUDER LIBRA REPU'),
        (1,'Vehicle','PCV YMIN LTNK YTNK STING DRIL MARA TELE BASIL YAHCR MIND DISK')]:
        s['buildable'].extend(dict(type=t,kind=kind,lane=line,cost=profile(t).cost) for t in codes.split())
    return s


def allied_siege(gun):
    """The two observed Allied sidebars with a balanced reserve and four guns."""
    s=seat()
    s['objects']=[obj(1,'GACNST',3,HOME),obj(2,'GAREFN',3,HOME)]
    s['buildable']=[]
    infantry='E1 GGI JUMPJET GHOST ENFO '
    if gun=='BASS':
        infantry+='RIOT'
        vehicles='ETNK FV ROBO COMA BASS ABRM AERO CRYO'
        tank,rifle='ABRM','RIOT'
    else:
        infantry+='CLEG'
        vehicles='KTNK ROBO TENGU HOWI VCARR BLZZ BFRT CRYO'
        tank,rifle='KTNK','CLEG'
    for kind,line,codes in [(0,'Infantry',infantry),(1,'Vehicle',vehicles)]:
        s['buildable'].extend(dict(type=t,kind=kind,lane=line,cost=profile(t).cost) for t in codes.split())
    for uid,t in enumerate([gun]*4+[tank]*9+['GGI']*7+[rifle]*8,100):
        s['objects'].append(obj(uid,t,int(t in (tank,gun)),HOME))
    return s


def wave(s,n=40):
    s['objects'].append(obj(5,'NACNST',3,GOAL,side=2))
    for j in range(n):
        s['objects'].append(obj(20+j,('SCAV','PLAG','SCRG','COYO')[j%4],int(j%4!=2)))
    s['survey']['terrain']=[[x,90,0,4,0,0,0,1,1,0,1] for x in (115,135,150)]


def mix(enemy=None):
    player=BotPlayer()
    p=ForcePlan()
    s=seat()
    if enemy:
        s['objects'].extend(obj(i+1000,enemy,int(enemy!='E2'),GOAL,side=2) for i in range(60))
    for j in range(10):
        p.observe(s)
        orders=p.reinforce(s,player)
        assert len(orders)==10
        for i,a in enumerate(orders):
            t=a['product']
            s['objects'].append(obj(20+10*j+i,t,int(p.lanes[t]=='Vehicle')))
            s['money']-=p.prices[t]
        s['frame']+=300
    return Counter(u['type'] for u in s['objects'] if u['side']==0 and u['kind']!=3)


class Replenish(unittest.TestCase):
    def setUp(self):
        self.s=seat()
        self.p=ForcePlan()
        self.b=BotPlayer()

    def test_blind_combined_arms_and_dynamic_counters(self):
        blind,armor,inf,air=map(mix,[None,'HTNK','E2','ZEP'])
        self.assertTrue(all(blind[t]>=5 for t in ('SCAV','PLAG','YURI','SCRG','COYO')),blind)
        self.assertGreater(armor['SCRG']+armor['SCAV'],blind['SCRG']+blind['SCAV'])
        self.assertGreater(air['COYO'],blind['COYO'])
        self.assertGreater(sum(n for t,n in inf.items() if 'inf' in profile(t).roles),
                           sum(n for t,n in armor.items() if 'inf' in profile(t).roles))
        self.assertTrue(all(n%5==0 for n in blind.values()))
        self.assertGreaterEqual(sum(n for t,n in blind.items() if profile(t).tier==3),75)

    def test_vehicle_artillery_does_not_veto_a_requested_infantry_lot(self):
        for gun in ('BASS','VCARR'):
            with self.subTest(gun=gun):
                s=allied_siege(gun)
                p=ForcePlan()
                p.observe(s)
                self.assertEqual(p.reserve['artillery'],4)
                self.assertFalse(p.steer(s,self.b,[order('ENFO',10)]))
                for status in ('Refused','Ok'):
                    batch=p.reinforce(s,self.b,blocked={'Vehicle'})
                    self.assertEqual([a['product'] for a in batch],['ENFO']*5)
                    p.receipt(batch,dict(statuses=[status]*5))
                    s['frame']+=48
                    p.observe(s)
                self.assertNotIn('ENFO',p.prefer)
                self.assertNotIn('ENFO',[a['product'] for a in p.reinforce(s,self.b,{'Vehicle'})])

    def test_siege_trial_is_explicit_and_cannot_bypass_range_or_spending_limits(self):
        for case in ('no request','outranged','emergency','budget','reserved','crowded','busy'):
            with self.subTest(case=case):
                s=allied_siege('BASS')
                if case=='outranged':
                    s['objects'].append(obj(6,'GTGCAN',3,GOAL,side=2))
                if case=='emergency':
                    s['objects'].append(obj(6,'E2',0,HOME,side=2))
                if case=='budget':
                    s['money']=1800+5*profile('ENFO').cost-1
                if case=='reserved':
                    s['_player_reserve']=1
                if case=='crowded':
                    s['objects'].extend(obj(i,'ENFO') for i in range(200,220))
                if case=='busy':
                    s['factories']['Infantry']=dict(type='E1',queued=3)
                p=ForcePlan()
                p.observe(s)
                if case!='no request':
                    p.steer(s,self.b,[order('ENFO',10)])
                self.assertNotIn('ENFO',[a['product'] for a in p.reinforce(s,self.b,{'Vehicle'})])

    def test_requested_siege_still_funds_missing_artillery_first(self):
        s=allied_siege('BASS')
        s['objects']=[u for u in s['objects'] if u['type']!='BASS']
        s.update(money=1800+5*profile('BASS').cost,_doctrine=dict(version=1,prefer=['ENFO']))
        self.p.observe(s)
        self.assertEqual([a['product'] for a in self.p.reinforce(s,self.b)],['BASS']*5)
        s['frame']+=120
        s['money']=50000
        s['objects'].extend(obj(i,'BASS',1) for i in range(200,205))
        self.p.observe(s)
        batch=self.p.reinforce(s,self.b,{'Vehicle'})
        self.assertEqual([a['product'] for a in batch],['ENFO']*5)
        self.p.receipt(batch,dict(statuses=['Ok']*5))
        self.assertIn('ENFO',self.p.filled)
        s['frame']+=120
        self.p.observe(s)
        self.assertNotIn('ENFO',[a['product'] for a in self.p.reinforce(s,self.b,{'Vehicle'})])

    def test_urgent_air_cover_wins_over_infantry_siege_preference(self):
        s=allied_siege('BASS')
        s['objects']=[u for u in s['objects'] if u['type']!='GGI']
        s['objects'].extend(obj(i,'RIOT') for i in range(150,155))
        s['objects'].extend(obj(i,'ZEP',1,GOAL,side=2) for i in range(200,205))
        self.p.observe(s)
        self.p.steer(s,self.b,[order('ENFO',10)])
        batch=self.p.reinforce(s,self.b,{'Vehicle'})
        self.assertEqual([a['product'] for a in batch],['GGI']*5)

    def test_trial_does_not_create_a_permanent_automatic_weight(self):
        s=allied_siege('VCARR')
        s['buildable']=[u for u in s['buildable'] if u['type'] in ('ENFO','VCARR')]
        self.p.observe(s)
        self.assertFalse(self.p.reinforce(s,self.b,{'Vehicle'}))
        self.p.steer(s,self.b,[order('ENFO',10)])
        batch=self.p.reinforce(s,self.b,{'Vehicle'})
        self.assertEqual([a['product'] for a in batch],['ENFO']*5)
        self.p.receipt(batch,dict(statuses=['Ok']*5))
        s['frame']+=48
        self.p.observe(s)
        self.assertFalse(self.p.reinforce(s,self.b,{'Vehicle'}))

    def test_snow_repeated_specialists_cannot_starve_both_lines(self):
        s=snow()
        wave(s,0)
        field=FieldCommand(GRID)
        priority=Priority(GRID)
        for turn in range(3):
            priority.publish(s)
            field.observe(s,priority)
            orders=field.plan.steer(s,self.b,[order(t) for t in
                    ('YURIPR','REPU','MIND','KAOS','DUNE','BASIL')])
            self.assertFalse(orders)
            batch=field.plan.reinforce(s,self.b)
            products=Counter(a['product'] for a in batch)
            self.assertEqual(sorted(products.values()),[5,5])
            self.assertTrue(set(products).isdisjoint({'MIND','YURIPR','REPU','TELE','KAOS','BASIL'}))
            for j,a in enumerate(batch):
                t=a['product']
                s['objects'].append(obj(100+10*turn+j,t,int(field.plan.lanes[t]=='Vehicle')))
            s['frame']+=480
        priority.publish(s)
        field.observe(s,priority)
        field.advance(s,priority,self.b,None,MissionMemory(),[],[])
        self.assertGreaterEqual(len(field.wave.members),18)
        self.assertTrue({'inf','armor','siege'}<=set(field.wave.jobs.values()))
        self.assertEqual(s['forces']['基地附近地面主攻人数'],30)
        self.assertGreaterEqual(field.plan.reserve['aa'],5)
        self.assertGreaterEqual(field.plan.reserve['siege'],5)

    def test_snow_replaces_distant_army_and_counts_real_queue_only_once(self):
        s=snow()
        s['objects']+=[obj(i,'MARA',1,GOAL) for i in range(200,240)]
        s['objects']+=[obj(i,'YAGGUN',3) for i in range(400,420)]
        s['objects']+=[obj(30,'MIND',1),obj(31,'YURIPR'),obj(32,'TELE',1),obj(33,'BASIL',1),
                       obj(34,'BRUTE',hp=1),obj(35,'MARA',1,PassengerCount=1)]
        s['factories']['Infantry']=dict(type='DUNE',queued=6)
        s['commitments']=[dict(head='DUNE',balance=300,tail=[['BRUTE',500]]*5)]
        self.p.observe(s)
        self.assertEqual(self.p.reserve['ground'],0)
        self.assertEqual(self.p.army['ground'],6)
        self.assertEqual(self.p.army['siege'],1)
        batch=self.p.reinforce(s,self.b)
        self.assertEqual(len(batch),5)
        self.assertTrue(all(not profile(a['product']).air and
                            not profile(a['product']).roles.intersection({'support','special'})
                            for a in batch))

    def test_basic_opening_with_refinery_below_old_money_threshold(self):
        self.s['buildable']=[a for a in self.s['buildable'] if a['type'] in ('INIT','HARP','QTNK','YTNK')]
        self.s['money']=8500
        self.p.observe(self.s)
        self.assertEqual(len(self.p.reinforce(self.s,self.b)),10)
        self.s['frame']+=480
        self.s['buildable']=[a for a in self.s['buildable'] if a['kind']==0]
        self.p.observe(self.s)
        self.assertEqual(len(self.p.reinforce(self.s,self.b)),5)

    def test_support_and_player_queues_remain_reserved(self):
        s=snow()
        self.p.observe(s)
        self.assertEqual(self.p.steer(s,self.b,[order('YENGINEER',1)]),[order('YENGINEER',1)])
        self.assertEqual(self.p.reinforce(s,self.b,{'Vehicle'},[order('INIT',5)]),[])
        self.assertEqual(self.p.reinforce(s,self.b,{'Infantry'},[order('MIND',5)]),[])

    def test_contacts_decay_and_seat_change(self):
        u=obj(9,'HTNK',1,GOAL,side=2)
        self.s['objects'].extend([u,obj(10,'ZEP',1,GOAL,side=1),obj(11,'HARV',1,GOAL,side=2)])
        self.p.observe(self.s)
        self.p.observe(self.s)
        self.assertEqual(self.p.foes,{'armor':1})
        self.s['objects'].remove(u)
        self.s['frame']+=600
        self.p.observe(self.s)
        self.assertEqual(self.p.threat['armor'],.5)
        self.s['frame']+=600
        self.p.observe(self.s)
        self.assertFalse(self.p.contacts)
        self.p.steer(self.s,self.b,[order('SCAV')])
        self.s['session']='new'
        self.p.observe(self.s)
        self.assertFalse(self.p.prefer)

    def test_obsolete_orders_cannot_lock_the_next_tech_tier(self):
        self.p.observe(self.s)
        self.b.tail={'Vehicle':[('YTNK',45)],'Infantry':[('HARP',35),('YENGINEER',2)]}
        self.p.adopt(self.b,{'Infantry'})
        self.assertNotIn('Vehicle',self.b.tail)
        self.assertEqual(self.b.tail['Infantry'][0],('HARP',35))
        self.p.adopt(self.b,())
        self.assertEqual(self.b.tail,{'Infantry':[('YENGINEER',2)]})
        orders=self.p.reinforce(self.s,self.b)
        self.assertEqual(len(orders),5)
        self.assertEqual({self.p.lanes[a['product']] for a in orders},{'Vehicle'})
        self.assertFalse(self.p.reinforce(self.s,self.b))

    def test_real_queue_wallet_player_and_specialist_limits(self):
        self.s['factories']['Vehicle']=dict(type='YMIN',queued=3)
        self.s['commitments']=[dict(head='YMIN',balance=500,tail=[['YMIN',1400],['PLAG',750]])]
        self.p.observe(self.s)
        self.assertEqual(self.p.miners,2)
        actions=self.p.steer(self.s,self.b,[order(t) for t in ('YMIN','HARP','PCV','DRIL','YENGINEER')])
        self.assertEqual(actions,[order('PCV',1),order('DRIL',5),order('YENGINEER',5)])
        self.assertFalse(self.p.reinforce(self.s,self.b,blocked={'Infantry'}))
        self.assertFalse(self.p.reinforce(dict(self.s,_player_reserve=1),self.b))
        self.assertFalse(self.p.reinforce(dict(self.s,money=4000),self.b))
        self.assertFalse(self.p.reinforce(dict(self.s,locked=True),self.b))
        self.assertFalse(self.p.reinforce(self.s,self.b,orders=[dict(op='stop')]*28))
        self.assertFalse(self.p.reinforce(self.s,self.b,orders=[order('YENGINEER',1)]))
        self.s['commitments'][0]['balance']=None
        self.assertFalse(self.p.reinforce(self.s,self.b))

    def test_cash_emergency_and_no_bottomless_basic_lots(self):
        self.s.update(money=1200,power=[60,240])
        self.p.observe(self.s)
        self.assertFalse(self.p.reinforce(self.s,self.b))
        self.s['objects'].append(obj(12,'E2',0,HOME,side=2))
        self.p.observe(self.s)
        orders=self.p.reinforce(self.s,self.b)
        self.assertEqual(len(orders),5)
        self.assertLessEqual(sum(self.p.prices[a['product']] for a in orders),1200)
        self.s['frame']+=90
        self.s['objects'].pop()
        self.s['objects'].extend(obj(i,'INIT') for i in range(100,145))
        self.s['objects'].extend(obj(i,'HARP') for i in range(145,190))
        self.s.update(money=3000,power=[500,100])
        self.p.observe(self.s)
        self.assertFalse(self.p.reinforce(self.s,self.b))

    def test_only_use_branch_offers(self):
        self.s['buildable']=[b for b in self.s['buildable'] if b['type'] not in ('SCAV','SCRG','PLAG','YURI')]
        self.p.observe(self.s)
        orders=self.p.reinforce(self.s,self.b)
        self.assertEqual(len(orders),10)
        self.assertTrue(all(a['product'] in self.p.options for a in orders))

    def test_pause_bit_missing_from_vera_snapshot(self):
        self.s['factories']['Vehicle']=dict(type='SCAV',ready=0,queued=1)
        self.s['commitments']=[dict(head='SCAV',balance=1400,tail=[])]
        self.p.observe(self.s)
        self.p.receipt([dict(op='pause',product='SCAV')],dict(statuses=['Ok']))
        self.s['frame']+=400
        self.p.observe(self.s)
        self.assertFalse(self.p.reinforce(self.s,self.b,{'Infantry'}))
        self.assertEqual(self.p.steer(self.s,self.b,[order('SCAV')]),[order('SCAV',5)])
        self.p.receipt([dict(op='cancel',product='SCAV')],dict(statuses=['Ok']))
        self.assertEqual(len(self.p.reinforce(self.s,self.b,{'Infantry'})),5)


def china():
    """Real F14616 China catalogue and prices. The nearby screen is synthetic."""
    s=seat()
    s.update(frame=14616,money=116223,power=[2463,900])
    s['objects']=[obj(1,'NACNST',3,HOME),obj(2,'NAREFN',3,HOME)]
    s['objects']+=[obj(10+i,t) for i,t in enumerate(['E2']*30+['FLAKT']*32)]
    s['buildable']=[]
    for kind,line,prices in [
        (0,'Infantry',dict(E2=60,FLAKT=150,DOG=100,SENGINEER=300,IVAN=500,DESOR=1100,SBTR=1000,YUNRU=1500)),
        (1,'Vehicle',dict(SMCV=3000,HARV=1400,CTNK=900,HTK=550,DRON=500,DTRUCK=1300,EMPR=2000,
                          SENT=1500,EDRN=750,CNTR=3000,ZEP=2400,ARMA=1200))]:
        s['buildable'].extend(dict(type=t,lane=line,kind=kind,cost=c) for t,c in prices.items())
    return s


class LimitedArtillery(unittest.TestCase):
    def setUp(self):
        self.plan=ForcePlan()
        self.player=BotPlayer()
        self.s=china()

    def supply(self,**kw):
        self.plan.observe(self.s)
        return self.plan.reinforce(self.s,self.player,**dict({'blocked':{'Infantry'}},**kw))

    def test_one_real_cannon_plus_regular_escorts_in_the_actual_roster(self):
        from strike_wave import _select
        from siege_supply import siege_range,standoff
        self.assertTrue(standoff('CNTR'))
        self.assertEqual(siege_range('CNTR'),18)
        self.assertFalse(standoff('EMPR'))
        for i,expected in enumerate((['CNTR'],['EMPR']*5)):
            batch=self.supply()
            self.assertEqual([a['product'] for a in batch],expected)
            self.plan.receipt(batch,{'statuses':['Ok']*len(batch)})
            self.s['objects'].extend(obj(200+i*10+j,t,1) for j,t in enumerate(expected))
            self.s['frame']+=500
        self.plan.observe(self.s)
        self.assertEqual(self.plan.reserve['artillery'],1)
        pool={u['id']:u for u in self.s['objects'] if u['kind']!=3}
        roles=_select(pool,HOME)
        self.assertEqual(roles[200],'siege')
        for role in ('armor','inf'):
            self.assertGreaterEqual(list(roles.values()).count(role),3)
        self.assertGreaterEqual(list(roles.values()).count('siege'),2)

    def test_ack_snapshot_gaps_stock_and_player_orders_never_duplicate(self):
        first=self.supply()
        self.assertEqual(len(first),1)
        self.assertFalse(self.supply())
        self.plan.receipt(first,{'statuses':['Ok']})
        self.s['frame']+=168
        self.assertNotIn('CNTR',[a['product'] for a in self.supply()])
        self.assertFalse(self.plan.steer(self.s,self.player,[order('CNTR')]))
        self.s['factories']['Vehicle']=dict(type='CNTR',queued=1)
        self.s['frame']+=500
        self.assertNotIn('CNTR',[a['product'] for a in self.supply()])
        self.assertEqual(self.plan.report({})['攻坚火力']['远炮在产'],1)
        self.s['factories'].clear()
        self.s['objects'].append(obj(201,'CNTR',1,GOAL))
        self.s['frame']+=600
        self.assertNotIn('CNTR',[a['product'] for a in self.supply()])
        self.assertFalse(self.plan.steer(self.s,self.player,[order('CNTR')]))
        self.s['objects'].pop()
        self.s['frame']+=200
        self.assertEqual(self.supply(),first)

    def test_refused_single_can_retry_but_not_in_a_burst(self):
        first=self.supply()
        self.plan.receipt(first,{'statuses':['Refused']})
        self.s['frame']+=48
        self.assertNotIn('CNTR',[a['product'] for a in self.supply()])
        self.s['frame']+=96
        self.assertEqual(self.supply(),first)
        self.s['session']='new'
        self.plan.observe(self.s)
        self.assertEqual(self.plan.steer(self.s,self.player,[order('CNTR',5)]*2),[order('CNTR',1)])
        self.assertFalse(self.plan.reinforce(self.s,self.player,{'Infantry'},first))

    def test_head_clearance_budget_priority_force_size_air_and_home_danger(self):
        for case in ('DRON','paused','reservation','tail','protected','cash','unfunded','hold','new',
                     'air','home','locked','absent','foreign'):
            with self.subTest(case=case):
                self.setUp()
                s=self.s
                if case=='DRON':
                    s['factories']['Vehicle']=dict(type='DRON',progress=42,queued=4)
                elif case=='paused':
                    s['factories']['Vehicle']=dict(type='DRON',queued=1,paused=True)
                elif case=='reservation':
                    s['_player_reserve']=1
                elif case=='tail':
                    self.player.tail={'Vehicle':[('CNTR',1)]}
                elif case=='protected':
                    s['_player_active']=True
                elif case=='cash':
                    s['money']=4799
                elif case=='unfunded':
                    s['commitments']=[dict(head='E2',balance=None)]
                elif case=='hold':
                    s['_doctrine']={'regroup':True}
                elif case=='new':
                    s['objects']=s['objects'][:12]
                elif case=='air':
                    s['objects']=[u for u in s['objects'] if u['type']!='FLAKT']
                    s['objects']+=[obj(i,'ZEP',1,GOAL,side=2) for i in range(250,256)]
                elif case=='home':
                    s['objects'].append(obj(252,'E2',0,HOME,side=2))
                elif case=='absent':
                    s['buildable']=[a for a in s['buildable'] if a['type']!='CNTR']
                elif case=='foreign':
                    next(a for a in s['buildable'] if a['type']=='CNTR')['lane']='Naval'
                batch=self.supply(blocked={'Vehicle','Infantry'} if case=='locked' else {'Infantry'})
                self.assertNotIn('CNTR',[a['product'] for a in batch])

    def test_one_open_order_or_exact_funds_do_not_require_five_unique_units(self):
        self.s['money']=4800
        self.assertEqual([a['product'] for a in self.supply(orders=[dict(op='move')]*31)],['CNTR'])
        self.assertFalse(self.supply(orders=[dict(op='move')]*32))

    def test_large_screen_adds_another_real_battery_before_short_range_preference(self):
        self.s=allied_siege('BASS')
        self.s['objects'].extend(obj(i,'GGI') for i in range(200,248))
        self.s['_doctrine']=dict(version=1,prefer=['ABRM'])
        self.assertEqual([a['product'] for a in self.supply()],['BASS']*5)


class ProductionPressure(unittest.TestCase):
    def setUp(self):
        # F26000 stock and post-NAPRIS offers, with a synthetic infantry front.
        s=self.s=china()
        s['buildable']+=[dict(type=t,cost=profile(t).cost,kind=0,lane='Infantry')
                         for t in ('SHK','FLAMER')]
        stock=['DESOR']*24+['SHK']*23+['FLAMER']*4+['FLAKT']*12+['E2']*2+['EMPR']*8+['CNTR']
        s['objects']=s['objects'][:2]+[obj(i+200,t,int(t in ('EMPR','CNTR')),HOME)
                                      for i,t in enumerate(stock)]
        s['objects']+=[obj(7,'FAWEAP',3,GOAL,side=2)]
        s['objects']+=[obj(i+500,'E2',0,GOAL,side=2) for i in range(44)]
        s['_doctrine']={'area':{'center':GOAL},'version':1}

    def infantry(self):
        p=ForcePlan()
        p.observe(self.s)
        return [a['product'] for a in p.reinforce(self.s,BotPlayer(),{'Vehicle'})]

    def test_factory_push_uses_troops_that_can_hurt_the_building(self):
        self.assertEqual(building_hit('DESOR'),0)
        self.assertGreater(building_hit('SHK'),building_hit('E2'))
        self.assertEqual(self.infantry(),['FLAMER']*5)
        self.s['_doctrine']['prefer']=['DESOR']
        self.assertEqual(self.infantry(),['DESOR']*5)
        self.s['objects']+=[obj(i+900,'ZEP',1,GOAL,side=2) for i in range(80)]
        self.assertEqual(self.infantry(),['FLAKT']*5)

    def test_home_breach_and_actual_sidebar_override_assault_weights(self):
        self.s['objects'].append(obj(904,'E2',0,HOME,side=2))
        self.assertEqual(self.infantry(),['DESOR']*5)
        self.s['objects'].pop()
        self.s['buildable']=self.s['buildable'][:-2]
        self.assertEqual(self.infantry(),['DESOR']*5)

    def test_production_defences_count_once_without_redirecting_the_main_front(self):
        s=allied_siege('BASS')
        s['_doctrine']=dict(area=dict(center=[90,160]),prefer=['ABRM'])
        s['objects']+=[obj(201,'NACNST',3,GOAL,side=2),obj(202,'NAWEAP',3,GOAL,side=2),
                       obj(203,'TESLA',3,[190,90],side=2),obj(204,'E2',0,GOAL,side=2)]
        s['objects']+=[obj(i,'TESLA',3,GOAL,side=2) for i in range(205,209)]
        p=ForcePlan()
        p.observe(s)
        self.assertEqual((p.local['fort'],p.local['inf'],p.base_guns),(0,0,4))
        self.assertEqual([a['product'] for a in p.reinforce(s,BotPlayer(),{'Infantry'})],['BASS']*5)
        self.assertEqual(s['_doctrine']['area']['center'],[90,160])


class AircraftSupply(unittest.TestCase):
    def setUp(self):
        self.p=ForcePlan()
        self.player=BotPlayer()
        self.s=seat()
        self.s['objects']+=[obj(3,'NAAIR',3,HOME),obj(4,'GAWEAP',3,GOAL,side=2)]
        self.s['buildable']=[self.offer('FOX')]

    @staticmethod
    def offer(t):
        return dict(type=t,cost=profile(t).cost,kind=2,lane='Aircraft')

    def supply(self,orders=(),blocked=()):
        self.p.observe(self.s)
        return self.p.reinforce(self.s,self.player,blocked,orders)

    def test_only_real_pad_strike_aircraft_and_best_available_bomber(self):
        for pad,code in [('NAAIR','FOX'),('YAAIRF','BLIGHT'),('YAAIRF','VENOM'),
                         ('GAHPAD','LIONH'),('GAAIRC','BEAG'),('GAAIRC','ORCA'),
                         ('GAAIRC','STORM'),('GAAIRC','FORTRESS')]:
            with self.subTest(code=code):
                self.setUp()
                self.s['objects'][2]['type']=pad
                self.s['buildable']=[self.offer(code)]
                self.assertEqual([a['product'] for a in self.supply()],[code]*2)
                self.assertEqual(self.p.report({})['飞机最近下单'][0],code)
        self.setUp()
        self.s['objects'][2]['type']='GAAIRC'
        self.s['buildable']=[self.offer(t) for t in ('BEAG','FORTRESS','HBIRD')]
        self.assertEqual([a['product'] for a in self.supply()],['FORTRESS']*2)

    def test_actual_free_docks_count_returning_active_and_support_flights(self):
        self.s['objects']+=[obj(50,'FOX',2,GOAL,mission=1,Ammo=1,target=4),
                            obj(51,'FOX',2,GOAL,mission=7,Ammo=0),obj(52,'DUST',2,HOME)]
        self.assertEqual(self.supply(),[dict(op='queue',product='FOX',units=[])])
        self.s['frame']+=240
        self.s['objects'].append(obj(53,'FOX',2,HOME))
        self.assertFalse(self.supply())
        self.assertEqual(self.s['objects'][4]['target'],4)
        self.assertEqual(self.s['objects'][5]['mission'],7)

    def test_no_automatic_purchase_without_valid_pad_real_offer_and_strike_target(self):
        for case in ('building','shared','dead','sold','support','wrong lane','wrong kind',
                     'unavailable','unpriced','ally','neutral','shared contact','invulnerable',
                     'air','capture','unknown'):
            with self.subTest(case=case):
                self.setUp()
                pad,enemy=self.s['objects'][2:]
                orders=[]
                if case=='building': pad['constructing']=True
                if case=='shared': pad['shared']=True
                if case=='dead': pad['hp']=0
                if case=='sold': orders=[dict(op='sell',units=[3])]
                if case=='support': self.s['buildable']=[self.offer(t) for t in ('HBIRD','DUST','SEIZER','HORNET')]
                if case=='wrong lane': self.s['buildable'][0]['lane']='Naval'
                if case=='wrong kind': self.s['buildable'][0]['kind']=1
                if case=='unavailable': self.s['buildable']=[]
                if case=='unpriced': self.s['buildable'][0]['cost']=0
                if case=='ally': enemy['side']=1
                if case=='neutral': enemy['side']=3
                if case=='shared contact': enemy['shared']=True
                if case=='invulnerable': enemy['iron_curtain_frames']=50
                if case=='air': enemy.update(type='FOX',kind=2)
                if case=='capture': orders=[dict(op='capture',target=4)]
                if case=='unknown': enemy['type']='UNKNOWN'
                self.assertFalse(self.supply(orders))

    def test_model_and_player_air_orders_keep_their_line(self):
        for case in ('queue','cancel','pause','take_product','locked','active','ready','reserve',
                     'tail','staged','ack','busy','paused','complete','poor','low power','ledger',
                     'regroup','mailbox','disabled'):
            with self.subTest(case=case):
                self.setUp()
                s=self.s
                orders=[]
                if case in ('queue','cancel','pause'): orders=[dict(op=case,product='FOX')]
                if case=='take_product': orders=[dict(op=case,factory=5)]
                if case=='active': s['_player_active']=True
                if case=='ready': s['_model_ready']=True
                if case=='reserve': s['_player_reserve']=1
                if case in ('tail','staged'): setattr(self.player,case,{'Aircraft':[('FOX',2)]})
                if case=='ack': self.player.air_ack=s['frame']
                if case=='busy': s['factories']['Aircraft']=dict(type='FOX',queued=1)
                if case=='paused': s['factories']['Aircraft']=dict(paused=True)
                if case=='complete': s['factories']['Aircraft']=dict(ready=1)
                if case=='poor': s['money']=7500
                if case=='low power': s['power']=[100,200]
                if case=='ledger': s['commitments']=[dict(head='EMPR',balance=None)]
                if case=='regroup': s['_doctrine']=dict(regroup=True)
                if case=='mailbox': orders=[dict(op='move')]*32
                if case=='disabled': s['locked']=True
                self.assertFalse(self.supply(orders,{'Aircraft'} if case=='locked' else ()))
                self.assertEqual(self.p.steer(s,self.player,[order('FOX',1)]),[order('FOX',1)])

    def test_spare_line_works_even_when_both_ground_lanes_are_busy_and_no_retry_burst(self):
        s=self.s
        s['buildable'].extend(seat()['buildable'])
        s['factories']=dict(Vehicle=dict(type='PLAG',queued=4),Infantry=dict(type='DUNE',queued=3))
        batch=self.supply([dict(op='move')]*31)
        self.assertEqual([a['product'] for a in batch],['FOX'])
        self.p.receipt(batch,dict(statuses=['Refused']))
        s['frame']+=48
        self.assertFalse(self.supply())
        s['frame']+=96
        self.assertEqual(len(self.supply()),2)
        self.assertFalse(self.supply())

    def test_field_uses_existing_production_path_with_other_ground_lots_first(self):
        s=self.s
        s['buildable'].extend(seat()['buildable'])
        priority=Priority(GRID)
        field=FieldCommand(GRID)
        priority.publish(s)
        field.observe(s,priority)
        actions=field.advance(s,priority,self.player,None,MissionMemory(),[],[])
        products=[a['product'] for a in actions if a['op']=='queue']
        self.assertEqual(len(products),12)
        self.assertEqual(products[-2:],['FOX']*2)
        self.assertNotIn('FOX',products[:-2])


class FieldTests(unittest.TestCase):
    def setUp(self):
        self.s=seat()
        self.field=FieldCommand(GRID)
        self.priority=Priority(GRID)
        self.player=BotPlayer()
        self.memory=MissionMemory()

    def tick(self):
        self.s['frame']+=60
        self.priority.publish(self.s)
        self.field.observe(self.s,self.priority)
        return self.field.advance(self.s,self.priority,self.player,None,self.memory,[],[])

    def test_player_recall_beats_old_model_and_retries_failure(self):
        wave(self.s,180)
        self.tick()
        ids=self.field.wave.members.copy()
        self.assertGreater(len(ids),64)
        self.priority.receive(8,'全军撤退',self.s)
        self.priority.receive(9,'听到了吗',self.s)
        self.field.observe(self.s,self.priority)
        self.assertFalse(self.field.wave.members)
        bad=dict(op='move',units=sorted(ids)[:4],cell=HOME)
        self.assertFalse(self.field.plan.steer(self.s,self.player,[bad],self.field.protected))
        recall=self.field.recall_orders(self.s,self.priority,[])
        self.assertEqual(len(recall),2)
        self.assertEqual(set(i for a in recall for i in a['units']),ids)
        self.field.receipt(recall,dict(statuses=['Ok','Refused']),self.s['frame'])
        self.assertEqual(self.field.recall_orders(self.s,self.priority,[]),recall[1:])
        self.field.receipt(recall[1:],dict(statuses=['Ok']),self.s['frame'])
        self.assertFalse(self.field.recall_orders(self.s,self.priority,[]))
        self.tick()
        self.assertFalse(self.field.wave.members)

    def test_no_drip_feed_preserve_scout_and_air_commands(self):
        wave(self.s)
        self.s['objects'].append(obj(99,'ORCA',2))
        self.field.observe(self.s,self.priority)
        bad=dict(op='attack_move',units=[20,21],cell=GOAL)
        scout=dict(op='move',units=[24],cell=GOAL)
        air=dict(op='attack',units=[99],target=5)
        local=dict(op='attack_move',units=[26],cell=HOME)
        self.assertEqual(self.field.screen(self.s,[bad,scout,air,local],[1],self.player),
                         ([scout,air,local],[0]))

    def test_scout_searches_the_fog_before_an_attack(self):
        self.s['objects'].append(obj(90,'YDOG'))
        self.s['survey'].update(explored=[[112,90]],unknown=[[120,90]],stride=8)
        orders=self.tick()
        self.assertEqual(orders[0],dict(op='move',units=[90],cell=[120,90]))
        self.assertFalse(self.field.wave.members)
        self.assertFalse(any(90 in a['units'] for a in self.tick()))

    def test_mass_air_attack_needs_cover(self):
        wave(self.s)
        for u in self.s['objects']:
            if u['type']=='COYO':
                u['type']='SCAV'
        self.s['objects'].extend(obj(i,'ZEP',1,GOAL,side=2) for i in range(200,206))
        self.tick()
        self.assertEqual(self.s['forces']['主力']['原因'],'缺防空掩护')
        self.s['objects'].extend(obj(i,'COYO',1) for i in range(220,225))
        self.tick()
        self.assertTrue(self.field.wave.members)

    def test_lost_base_checked_by_one_scout_without_fake_lock(self):
        self.s['objects'].extend([obj(90,'YDOG'),obj(91,'NACNST',3,GOAL,side=2)])
        self.tick()
        self.s['objects'].pop()
        self.s['frame']+=500
        actions=self.tick()
        self.assertEqual(actions[0],dict(op='move',units=[90],cell=GOAL))
        self.assertNotIn('target',actions[0])

    def test_next_confirmed_objective_after_loss_of_contact(self):
        wave(self.s)
        self.tick()
        self.s['objects']=[u for u in self.s['objects'] if u['id']!=5]
        self.s['objects'].append(obj(6,'NAWEAP',3,[160,96],side=2))
        self.s['events']=[dict(kind='killed',unit=5)]
        self.tick()
        self.assertEqual(self.field.wave.target['id'],6)
        self.assertNotEqual(self.field.wave.phase,'回撤')

    def test_overmatch_and_unexpected_threat(self):
        wave(self.s)
        self.s['objects'].extend(obj(i,'SCAV',1,GOAL,side=2) for i in range(100,160))
        self.tick()
        self.assertFalse(self.field.wave.members)
        self.assertEqual(self.s['forces']['主力']['阶段'],'补强')
        del self.s['objects'][-60:]
        self.tick()
        self.assertTrue(self.field.wave.members)
        self.s['objects'].extend(obj(i,'SCAV',1,GOAL,side=2) for i in range(100,160))
        self.s['objects'][4].update(TargetInRange=True)
        orders=self.tick()
        self.assertEqual(self.field.wave.phase,'回撤')
        self.assertFalse(any(a['op'].startswith('attack') for a in orders))

    def test_known_base_launches_and_receives_while_priority_and_chat_survive(self):
        original=driver.Engine.read
        def read(engine,*args):
            s=original(engine,*args)
            if 'objects' not in s:
                return s
            sample=seat()
            s['objects'][0]['cell']=HOME
            sample['buildable']=[a for a in sample['buildable'] if a['lane']=='Vehicle']
            wave(sample,0)
            # Full skirmish driver uses a real 200-unit column. Leave spare
            # defenders for the two probes and the independent PCV request.
            for j in range(230):
                t=('SCAV','PLAG','SCRG','YTNK','QTNK')[j%5]
                sample['objects'].append(obj(1200+j,t,int(t!='SCRG')))
            s.update(buildable=sample['buildable'],survey=sample['survey'])
            s['objects']+= [dict(o,deployed=0) for o in sample['objects'][2:] if o['id'] not in (40,41)]
            return s
        original_write=driver.Path.write_text
        def write(path,text,*args,**kw):
            if path.name=='mission.json':
                text=json.dumps(dict(name='offline',skirmish=True))
            return original_write(path,text,*args,**kw)
        test=driver.PriorityDriverTest()
        self.addCleanup(test.doCleanups)
        with patch.object(driver.Engine,'read',read),patch.object(driver.Path,'write_text',write):
            engine,tactics,chats=test.simulate(26)
        self.assertTrue(all(len(b['orders'])<=32 for b in engine.orders))
        queue=[a['product'] for b in engine.orders for a in b['orders'] if a['op']=='queue']
        self.assertEqual(queue[0],'PCV')
        self.assertEqual(engine.yard,engine.center)
        self.assertIn('混编与出击',chats[0]['战况'])
        self.assertTrue(any('混编与出击' in t['即时'] for t in tactics))
        pushes=[[a for a in b['orders'] if a['op']=='attack_move' and a.get('cell')==GOAL]
                for b in engine.orders]
        initial=next((g for g in pushes if len(g)>=4),[])
        self.assertEqual([len(a['units']) for a in initial],[64,64,64,8])
        self.assertEqual(len({i for a in initial for i in a['units']}),200)
        self.assertIn('混编与出击',json.loads(brief({'帧':10,'混编与出击':chats[0]['战况']['混编与出击']},'',None)[-1]['content']))
