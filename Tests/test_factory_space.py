"""Legal preview ranking and the installed MO 3.3.6 foundation data."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from factory_space import apron,building_cells,clear_sites,gate
from placement import Placement,relative


def unit(code,x,y,uid=1,**attrs):
    return dict(dict(type=code,cell=[x,y],id=uid,kind=3,hp=400,side=0),**attrs)


def seat(code,cells,objects=(),line='Building',placement='building'):
    return dict(session='gate',frame=500,objects=[unit('YACNST',100,95,10),*objects],
                factories={line:dict(type=code,ready=1,placement=placement,sites=cells)})


def choose(s,direction='就近'):
    lane,f=next(iter(s['factories'].items()))
    p=Placement()
    p.sync(s)
    p.plans[lane]=(f['type'],direction)
    return p.advance(s)[0]['cell']


class Geometry(unittest.TestCase):
    def test_factory_track_and_external_clearance(self):
        for code in ('GAWEAP','NAWEAP','YAWEAP','FAWEAP','NAFIST','YAWEAPB'):
            with self.subTest(code=code):
                u=unit(code,50,87)
                self.assertEqual(gate(u),(54,88))
                self.assertEqual(len(building_cells(u)),15)
                self.assertTrue({(54,88),(55,88),(56,88)}<=apron(u))
                self.assertEqual(apron(u)&building_cells(u),{(54,88)})

    def test_preferred_and_alternative_infantry_cells(self):
        for code,door,size in [('GAPILE',(51,82),6),('NAHAND',(52,82),4),
                               ('YABRCK',(52,81),6),('FABARR',(52,82),8)]:
            for suffix in ('','B'):
                u=unit(code+suffix,50,80)
                self.assertEqual(gate(u),door)
                self.assertIn(door,apron(u))
                self.assertGreater(len(apron(u)),1)
                self.assertEqual(len(building_cells(u)),size)
                self.assertFalse(building_cells(u)&apron(u))

    def test_real_custom_shapes_and_nonproducers(self):
        reactor=building_cells(unit('NANRCT',50,80))
        self.assertEqual(len(reactor),14)
        self.assertNotIn((50,83),reactor)
        self.assertIn((51,83),reactor)
        self.assertEqual(len(building_cells(unit('GASTAS',50,80))),7)
        for t in ('YAYARD','YAPOWR','YARIREFN','YACNST','UNKNOWN'):
            self.assertIsNone(gate(unit(t,50,80)))
            self.assertFalse(apron(unit(t,50,80)))
        self.assertFalse(building_cells(unit('HTNK',50,80,kind=1)))
        self.assertFalse(building_cells({}))

    @patch('factory_space._foundations',return_value={})
    def test_missing_mix_fallback(self,_):
        self.assertEqual(len(building_cells(unit('NAWEAPB',1,2))),15)
        self.assertEqual(building_cells(unit('UNKNOWN',1,2)),{(1,2)})


class PlacementTests(unittest.TestCase):
    def test_avoid_blocking_both_outer_cells_and_room_to_turn(self):
        factory=unit('YAWEAP',100,100)
        good=[108,101]
        for bad in ([105,101],[106,101],[105,99]):
            # The northwest corner of [105,99] misses the apron but the
            # lower row of its 2x2 foundation intersects the turning space.
            self.assertEqual(choose(seat('YAPOWR',[bad,good],[factory])),good)
        self.assertEqual(choose(seat('YAPOWR',[[105,101],[105,99]],[factory])),[105,99])

    def test_allow_explicit_cell_and_preserve_same_direction(self):
        bad,good,opposite=[105,101],[108,101],[98,101]
        s=seat('YAPOWR',[bad,opposite,good],[unit('YAWEAP',100,100)])
        self.assertEqual(relative([100,95],bad),'下')
        self.assertEqual(relative([100,95],good),'下')
        self.assertEqual(choose(s,'下'),good)
        s['factories']['Building']['sites'].remove(good)
        self.assertEqual(choose(s,'下'),bad)
        opts=SimpleNamespace(active={'YAPOWR':'Building'},lanes={},available={},
                             place={'YAPOWR':[bad,opposite]})
        explicit=dict(op='place',product='YAPOWR',cell=bad)
        self.assertEqual(Placement().prepare(s,s,[explicit],opts)[0],[explicit])

    def test_no_illegal_fallback_or_remote_ally(self):
        factory=unit('YAWEAP',100,100)
        bad=[105,101]
        for sites in ([bad],[bad,[106,101]],[bad,[170,170]]):
            self.assertEqual(choose(seat('YAPOWR',sites,[factory])),bad)
        s=seat('YAPOWR',[bad,[108,101]],[factory])
        s['blocked_sites']={'YAPOWR':[[108,101]]}
        self.assertEqual(choose(s),bad)

    def test_prevent_new_factory_facing_existing_obstruction(self):
        for t,wall in [('YAWEAP',[105,101]),('YABRCK',[102,101])]:
            with self.subTest(code=t):
                s=seat(t,[[100,100],[100,105]],[unit('YAPOWR',*wall)])
                self.assertEqual(choose(s),[100,105])
                s['objects'].pop()
                s['survey']=dict(terrain=[[*wall,0,4,0,0,0,0,0,1,1]])
                self.assertEqual(choose(s),[100,105])
                s['survey']['terrain'][0][7:9]=[None,None]
                self.assertEqual(choose(s),[100,100])

    def test_no_effect_on_upgrades_special_placement_and_dead_factories(self):
        bad,good=[105,101],[108,101]
        for code,placement in [('YACVLT','upgrade'),('GAWALL','wall'),('YAYARD','building')]:
            s=seat(code,[bad,good],[unit('YAWEAP',100,100)],placement=placement)
            self.assertEqual(choose(s),bad)
        s=seat('YAPOWR',[bad,good],[unit('YAWEAP',100,100,hp=0)])
        self.assertEqual(choose(s),bad)

    def test_defensive_preview_and_barracks_backup(self):
        bad,good=[105,101],[108,101]
        s=seat('YAGGUN',[bad,good],[unit('YAWEAP',100,100)],'Defense')
        self.assertEqual(choose(s),good)
        u=unit('YABRCK',100,100)
        self.assertEqual(clear_sites(dict(objects=[u]),'YAPOWR',[[100,103],good]),[good])


if __name__=='__main__':
    unittest.main()
