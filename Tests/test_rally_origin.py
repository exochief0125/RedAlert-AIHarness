"""Reproduce the trapped median soldier without a game or a hidden map."""
import unittest
from math import dist

from column_route import ColumnRoute,center,neighbors,rally_origin,surface,vicinity
from factory_space import apron
from raid_target import TargetBook
from strike_wave import StrikeWave,march_slots
from test_strike_wave import GRID,obj


POCKET=(47,146)


def scene():
    # Reduced seventh game. Seven tiles walled off by the production block.
    # Twelve men in the pocket. Seventy others share surrounding open ground.
    roads=[]
    for y in range(116,175):
        if y<144 or y>151:
            roads.append([y,20,90,2,0])
            continue
        roads.extend(([y,20,44,2,0],[y,51,90,2,0]))
        if 145<=y<=148:
            roads.append([y,47,48 if y==148 else 47,2,0])
        if y in (149,150):
            roads.append([y,48,48,2,0])
    locations=[(47,y) for y in range(145,149) for _ in range(3)]
    for i in range(35):
        locations.extend([(32+i%6,155+i//6),(58+i%6,128+i//6)])
    team=[obj(i+20,('INIT','HARP','DUNE','SCRG')[i%4],0,p) for i,p in enumerate(locations)]
    s=dict(frame=119640,session='courtyard',house=1,seat='ally',
           bot=dict(active=True,slot=2,domains=15,human_house=0),
           survey=dict(roads=roads,frame=119640),
           objects=team+[obj(1,'YACNST',3,(45,137)),obj(2,'NAWEAP',3,(157,60),side=2)])
    return s,team


def component(tiles,start):
    todo=[start]
    seen={start}
    while todo:
        for q,_ in neighbors(todo.pop(),tiles):
            if q not in seen:
                todo.append(q)
                seen.add(q)
    return seen


class AssemblyTests(unittest.TestCase):
    def test_82_men_12_in_seven_cell_pocket(self):
        s,team=scene()
        self.assertEqual(center(team),POCKET)
        tiles=surface(s)
        old=component(tiles,POCKET)
        self.assertEqual(len(old),7)
        self.assertEqual(sum(tuple(u['cell']) in old for u in team),12)
        route=ColumnRoute()
        route.plan(s,team,(157,60),gather=True)
        self.assertFalse(route.complete)  # Shroud is not proof of a road.
        self.assertIsNotNone(route.gather)
        new=component(tiles,route.gather)
        self.assertEqual(sum(tuple(u['cell']) in new for u in team),70)
        slots=march_slots(s,route.gather,{u['id']:u for u in team})
        self.assertEqual(len(set(slots.values())),4)
        self.assertTrue(set(slots.values())<=new)
        self.assertGreater(len(vicinity(s,route.gather,8,True)),56)

    def test_reachable_origin_repairs_route_without_faking_a_path(self):
        s,team=scene()
        route=ColumnRoute()
        route.plan(s,team,(86,132))
        self.assertFalse(route.complete)
        route.plan(s,team,(86,132),gather=True)
        self.assertTrue(route.complete)
        self.assertEqual(route.path[0],route.gather)
        self.assertLessEqual(dist(route.path[-1],(86,132)),5)

    def test_native_wave_moves_only_its_roster_and_keeps_the_real_quorum(self):
        s,team=scene()
        wave=StrikeWave(GRID)
        book=TargetBook(GRID)
        orders=wave.advance(s,book,{team[-1]['id']})
        self.assertEqual(wave.phase,'集结')
        self.assertNotIn(team[-1]['id'],wave.members)
        old=component(surface(s),POCKET)
        self.assertNotIn(wave.rally,old)
        self.assertTrue(orders)
        self.assertTrue(all(a['op']=='move' and tuple(a['cell']) not in old for a in orders))
        self.assertTrue(all(set(a['units'])<=wave.members for a in orders))
        self.assertLess(wave.arrived,len(wave.members)*.7)
        s['frame']+=8
        wave.advance(s,book)
        self.assertEqual(wave.phase,'集结')

    def test_never_park_on_bridge_or_gate_and_keep_healthy_median(self):
        s,team=scene()
        for u in team:
            u['cell']=[60,132]
        self.assertEqual(rally_origin(s,surface(s),team,(157,60)),(60,132))
        plant=obj(4,'YAWEAP',3,(55,131))
        s['objects'].append(plant)
        self.assertIn((60,132),apron(plant))
        p=rally_origin(s,surface(s),team,(157,60))
        self.assertIsNotNone(p)
        self.assertNotIn(p,apron(plant))
        s['survey']['roads']=[[132,55,70,2,2]]
        self.assertIsNone(rally_origin(s,surface(s),team,(157,60)))

    def test_incomplete_or_stale_survey_cannot_promote_a_visible_minority(self):
        s,team=scene()
        s['survey']['frame']-=200
        self.assertIsNone(rally_origin(s,surface(s),team,(157,60)))
        self.assertIsNone(rally_origin(s,{POCKET:(2,0)},team,(157,60)))


if __name__=='__main__':
    unittest.main()
