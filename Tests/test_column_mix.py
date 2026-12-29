"""Run the real column selector through linked games and live changes of production."""
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from column_mix import previous_orders,STYLES
from field_command import FieldCommand
from player_priority import Priority
from test_strike_wave import GRID
from mission_memory import MissionMemory

from collections import Counter
from column_mix import PACKAGES
from mass_assault import ColumnPlan
from unit_roles import profile
from production import BotPlayer
from test_force_plan import seat
from test_strike_wave import HOME, GOAL, obj
from upgrade_slots import mo_rules
kinds={code.upper(): kind for kind,k in enumerate(('infantrytypes','vehicletypes','aircrafttypes')) for code in mo_rules()[k].values()}
def play(c,previous=None,foes=None,turns=18,last_style=''):
    force=set(' '.join(PACKAGES[c]).split())
    s=seat()
    s['country_name']=c
    s['buildable']=[dict(type=t,kind=kinds[t],cost=profile(t).cost,lane=['Infantry','Vehicle','Aircraft'][kinds[t]]) for t in sorted(force)]
    s['objects'].append(obj(9999,'NACNST',3,GOAL,side=2,owner=2))
    for i,t in enumerate(foes or []):s['objects'].append(obj(10000+i,t,kinds[t],GOAL,side=2,owner=2))
    p=ColumnPlan()
    p.previous=Counter(previous or {})
    p.last_style=last_style
    product=Counter()
    player=BotPlayer()
    for n in range(turns):
        s['frame']+=250
        p.observe(s)
        o=p.reinforce(s,player)
        p.receipt(o,dict(statuses=['Ok']*len(o)))
        for a in o:
            t=a['product']
            product[t]+=1
            s['objects'].append(obj(100+len(s['objects']),t,kinds[t],HOME))
    return product,p.rotation.label


class LiveMix(unittest.TestCase):
    def test_same_unlocked_menu_and_opposition_after_last_game(self):
        # Hold the battle fixed, including session, and vary only last game's evidence.
        for nation in PACKAGES:
            with self.subTest(nation=nation):
                first,style=play(nation)
                next_game,other=play(nation,first,last_style=style)
                self.assertNotEqual(style,other)
                self.assertNotEqual(first,next_game)
                self.assertEqual(sum(first.values()),sum(next_game.values()))
                self.assertTrue(all(n%5==0 for n in next_game.values()))

    def test_package_ids_and_branch_restrictions(self):
        rules=mo_rules()
        self.assertEqual(set(PACKAGES),{rules['countries'][str(i)] for i in range(12)})
        for name,groups in PACKAGES.items():
            self.assertEqual(len(STYLES[name]),len(groups))
            for t in ' '.join(groups).split():
                r=rules[t.lower()]
                self.assertIn(kinds[t],(0,1))
                if 'requiredhouses' in r:self.assertIn(name,r['requiredhouses'].split(','),t)
                self.assertNotIn(name,r.get('forbiddenhouses','').split(','),t)

    def test_air_pressure_overrides_repetition_cost(self):
        for nation in ('ussr','psicorps','scorpioncell','headquaters'):
            def aa(enemy):
                army,_=play(nation,foes=[enemy]*35)
                return sum(n for t,n in army.items() if 'aa' in profile(t).roles)
            self.assertGreater(aa('ZEP'),aa('HTNK'),nation)

    def test_requested_controls_and_factory_aircraft_are_really_ordered(self):
        s=seat()
        s['country_name']='psicorps'
        pool='LTNK MARA TELE MIND YURIPR VIRUS DUNE HARP BASIL DISK YAHCR STING'
        s['buildable']=[dict(type=t,kind=kinds[t],cost=profile(t).cost,
                          lane=['Infantry','Vehicle'][kinds[t]]) for t in pool.split()]
        s['objects'] += [obj(20+i,'MARA',1,HOME) for i in range(20)]
        player,p=BotPlayer(),ColumnPlan()
        p.observe(s)
        requests=[dict(op='queue',product=t,count=5) for t in ('YURIPR','BASIL')]
        self.assertFalse(p.steer(s,player,requests))
        self.assertFalse(p.reinforce(s,player,{'Infantry','Vehicle'}))
        orders=p.reinforce(s,player)
        self.assertEqual(Counter(a['product'] for a in orders),{'YURIPR':5,'BASIL':5})
        p.receipt(orders,dict(statuses=['Refused']*10))
        self.assertFalse(p.rotation.issued)
        s['frame']+=100
        p.observe(s)
        retry=p.reinforce(s,player)
        self.assertEqual(orders,retry)
        p.receipt(retry,dict(statuses=['Ok']*10))
        self.assertEqual(p.rotation.issued,{'YURIPR':5,'BASIL':5})
        s['frame']+=100
        s['objects'] += [obj(100+i,'YURIPR',0,HOME) for i in range(5)]
        p.observe(s)
        p.steer(s,player,requests)
        self.assertTrue(all(a['product'] not in ('BASIL','YURIPR') for a in p.reinforce(s,player)))
        self.assertIn('本波选兵',p.report({}))

    def test_wings_obey_hold_and_cannot_be_overwritten_by_old_tactic(self):
        f,p,player=FieldCommand(GRID,mass=True),Priority(GRID),BotPlayer()
        p.mass=True
        s=seat()
        s['objects'] += [obj(i,'ZEP',1,HOME) for i in range(20,25)]
        s['objects'].append(obj(800,'NACNST',3,GOAL,side=2,owner=2))
        p.publish(s)
        f.observe(s,p)
        orders=f.advance(s,p,player,None,MissionMemory(),[],[])
        self.assertIn(dict(op='attack',units=list(range(20,25)),target=800),orders)
        f.receipt(orders,dict(statuses=['Ok']*len(orders)),s['frame'])
        move=dict(op='move',cell=HOME,units=list(range(20,25)))
        self.assertEqual(f.screen(s,[move],[],player)[0],[])
        p.receive(1,'别进攻，等我命令',s)
        s['frame']+=32
        f.observe(s,p)
        self.assertFalse(f.wings.reserved)
        self.assertFalse(any(a['op']=='attack' for a in f.advance(s,p,player,None,MissionMemory(),[],[])))

    def test_archive_respects_seat_hidden_matches_and_current_run(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'memory').mkdir()
            with closing(sqlite3.connect(root/'memory'/'teammate.sqlite3')) as db:
                db.executescript('CREATE TABLE games(run,country,facts);CREATE TABLE hidden(run);')
                for run,c in [('team-1','6'),('team-2','6'),('team-3','3'),('coop-4','6'),('team-5','6')]:
                    db.execute('insert into games values(?,?,?)',(run,c,json.dumps(
                        dict(排产受理={'DUNE':25,'MARA':20},主力打法=run))))
                db.execute("insert into hidden values('team-2')")
                db.commit()
            accepted,style=previous_orders(root/'runs'/'team-5','psicorps')
            self.assertEqual(style,'team-1')
            self.assertEqual(accepted['DUNE'],25)
            self.assertFalse(previous_orders(root/'runs'/'team-5','guild1')[0])
