"""Live sidebar and reserve regressions. No game or inference process."""
import unittest
from collections import Counter

from force_plan import ForcePlan
from production import BotPlayer
from siege_supply import siege_range,standoff
from test_force_plan import seat,snow,obj,GOAL
from unit_roles import profile


def fortified(source=snow):
    s=source()
    s['_doctrine']=dict(target=5,version=1,prefer=['DUNE','BRUTE','MARA'])
    s['objects'].append(obj(5,'NAWEAP',3,GOAL,side=2))
    for start,t,count,kind,side in [(10,'DUNE',40,0,0),(60,'BRUTE',25,0,0),
                                    (90,'HARP',5,0,0),(100,'TESLA',7,3,2),
                                    (110,'NAFLAK',3,3,2)]:
        for i in range(start,start+count):
            s['objects'].append(obj(i,t,kind,GOAL if side else [96,90],side=side))
    return s


def production(s,**kwargs):
    plan=ForcePlan()
    plan.observe(s)
    return Counter(a['product'] for a in plan.reinforce(s,BotPlayer(),**kwargs))


class SiegeSupply(unittest.TestCase):
    def test_offensive_slots_not_scanners_rifles_or_debuffs(self):
        for t,n in [('PLAG',14),('SREF',13.5),('V3',20),('VCARR',20),('TARCHIA',18),
                    ('STALKER',12),('BURA',15),('BASS',15)]:
            with self.subTest(t=t):
                self.assertEqual(siege_range(t),n)
                self.assertTrue(standoff(t))
        for t,n in [('TELE',13.5),('BASIL',10.5),('DUNE',8),('GHOST',1.83),
                    ('SYNC',0),('YAHCR',0),('UNKNOWN',0)]:
            with self.subTest(t=t):
                self.assertEqual(siege_range(t),n)
                self.assertFalse(standoff(t))

    def test_fortified_objective_refills_only_the_available_branch(self):
        for t in ('PLAG','STALKER','SREF','BASS','V3','BURA','TARCHIA'):
            with self.subTest(t=t):
                s=fortified()
                kind=int(t!='STALKER')
                s['buildable'].append(dict(type=t,kind=kind,cost=profile(t).cost))
                s['traffic']={'拥堵点数':2}
                # Repeated short-range preferences may not bypass traffic.
                self.assertEqual(production(s),{t:5})

    def test_airships_at_home_do_not_replace_ground_support_against_flak(self):
        s=fortified()
        s['objects'].extend(obj(i,'BASIL',1,moving=1,destination=[97,90]) for i in range(200,221))
        batch=production(s)
        self.assertEqual(batch['TELE'],5)
        self.assertEqual(batch['DUNE']+batch['BASIL']+batch['BRUTE'],0)
        s['objects']=[o for o in s['objects'] if o['type']!='NAFLAK']
        self.assertEqual(production(s)['MARA'],5)

    def test_deployed_screen_does_not_block_next_wave(self):
        s=fortified()
        for u in s['objects']:
            if u['type']=='DUNE':
                u['cell']=GOAL
        self.assertEqual(production(s)['DUNE'],5)

    def test_real_queued_guns_and_defense_disappearance_release_hold(self):
        s=fortified(seat)
        s['traffic']={'拥堵点数':2}
        s['factories']['Vehicle']=dict(type='SCAV',queued=6)
        s['commitments']=[dict(head='SCAV',balance=700,tail=[['PLAG',750]]*5)]
        s['objects'].extend(obj(i,'PLAG',1) for i in range(400,405))
        p=ForcePlan()
        p.observe(s)
        self.assertEqual(p.army['artillery'],10)
        info=p.report({})['攻坚火力']
        self.assertEqual((info['地面远炮'],info['远炮在产']),(5,5))
        s.update(factories={},commitments=[])
        self.assertEqual(production(s),{'PLAG':5})
        s['objects']=[o for o in s['objects'] if o['type']!='TESLA']
        self.assertFalse(production(s))

    def test_serial_queue_reservations_and_spending_protected(self):
        s=fortified(seat)
        s['traffic']={'拥堵点数':1}
        self.assertFalse(production(s,blocked={'Vehicle'}))
        self.assertFalse(production(dict(s,_player_reserve=1)))
        self.assertFalse(production(dict(s,money=5500)))
        self.assertFalse(production(dict(s,money=8000,_outpost_reserve=3000)))
        for live in (dict(queued=2),dict(ready=1),dict(paused=True)):
            self.assertFalse(production(dict(s,factories={'Vehicle':dict(live,type='SCAV')})))
        self.assertFalse(production(s,orders=[dict(op='queue',product='YMIN')]))

    def test_one_remaining_batch_reaches_the_later_vehicle_line(self):
        s=fortified(seat)
        p=ForcePlan()
        p.observe(s)
        p.last['Vehicle']=s['frame']-90
        batch=p.reinforce(s,BotPlayer(),orders=[dict(op='move')]*27)
        self.assertEqual([a['product'] for a in batch],['PLAG']*5)

    def test_ground_over_air_and_adjacent_front_not_mapwide_forts(self):
        s=fortified()
        s['objects']=[o for o in s['objects'] if o['type']!='NAFLAK']
        s['buildable']=[o for o in s['buildable'] if o['type']!='TELE']
        self.assertEqual(production(s)['BASIL'],5)
        s['_doctrine']['area']=dict(center=[90,160])
        self.assertEqual(production(s)['MARA'],5)


if __name__=='__main__':
    unittest.main()
