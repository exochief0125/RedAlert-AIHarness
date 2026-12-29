"""Placement-only checks. No game process, model or map files."""
from types import SimpleNamespace
import unittest

from placement import Placement,relative


HOME=[45,137]
HOT=[47,131]
REAR=[34,141]


def unit(code,cell,**kw):
    return dict(dict(type=code,cell=cell,side=0,kind=3,hp=1200,max=1200),**kw)


def state(*assets,code='NAWEAP',cells=None):
    return dict(session='protect',frame=8520,objects=[unit('NACNST',HOME),*assets],
                factories={'Building':dict(type=code,ready=1,placement='building',
                                           sites=cells if cells is not None else [HOT,REAR])})


def pick(s,planner=None,direction='就近'):
    p=planner or Placement()
    p.sync(s)
    p.plans['Building']=(s['factories']['Building']['type'],direction)
    orders=p.advance(s)
    return orders[0]['cell'] if orders else None


class FactoryShelterTests(unittest.TestCase):
    def test_reduced_china_frame_43064_risk_can_outweigh_a_tight_turn(self):
        # Subset of an actual 44-cell preview. NAFLAK narrows the side
        # of the exit but does not block the three central track cells.
        from factory_space import site_clearance
        s=state(unit('NAWEAP',[43,126],hp=316),unit('NAWEAP',[32,134]),
                unit('NAFLAK',[41,129]),unit('MOTOR',[58,127],side=2,kind=1),
                unit('NAFTUR',[56,151],side=2),
                cells=[[51,130],[35,127],[35,128],[56,134],[48,151]])
        s['frame']=43064
        clear,tight,blocked=site_clearance(s,'NAWEAP',s['factories']['Building']['sites'])
        self.assertIn([51,130],clear)
        self.assertIn([35,127],tight)
        self.assertIn([35,128],blocked)
        self.assertEqual(pick(s),[35,127])

    def test_reduced_china_frame_48288_keep_a_separate_open_production_line(self):
        s=state(unit('NAWEAP',[43,126]),unit('NAWEAP',[32,134]),
                unit('NAWEAP',[51,130]),unit('NATEK',[49,135]),
                cells=[[45,123],[44,134],[50,151]])
        s['frame']=48288
        self.assertEqual(pick(s),[50,151])

    def test_do_not_cluster_second_plant_across_all_factions(self):
        for t in ('GAWEAP','NAWEAP','YAWEAP','FAWEAP','NAFIST','YAWEAPB'):
            with self.subTest(code=t):
                self.assertEqual(pick(state(unit(t,[49,135]),code=t)),REAR)

    def test_keep_original_when_no_evidence_or_not_a_production_line(self):
        self.assertEqual(pick(state()),HOT)
        self.assertEqual(pick(state(unit('NAWEAP',[49,135],hp=0))),HOT)
        self.assertEqual(pick(state(unit('NAWEAP',[49,135]),code='NAPOWR')),HOT)
        self.assertEqual(pick(state(unit('HARV',[49,130],side=2,kind=1))),HOT)

    def test_rebuild_remembers_damage_but_expires_and_resets(self):
        for dt,session,want in [(1500,'protect',REAR),(3600,'protect',HOT),
                                (-100,'protect',HOT),(1000,'new',HOT)]:
            with self.subTest(delta=dt,session=session):
                planner=Placement()
                s=state(unit('NAWEAP',HOT,hp=144))
                planner.observe(s)
                s['objects'].pop()
                s.update(frame=s['frame']+dt,session=session)
                self.assertEqual(pick(s,planner),want)

    def test_sale_or_new_construction_is_not_a_damage_event(self):
        for u in (unit('NAWEAP',HOT),unit('NAWEAP',HOT,constructing=True,hp=5),
                  unit('NAWEAP',HOT,hp=123,side=1)):
            planner=Placement()
            planner.observe(state(u))
            self.assertEqual(pick(dict(state(),frame=9000),planner),HOT)

    def test_avoid_the_approach_indicated_by_current_fire(self):
        self.assertEqual(pick(state(unit('IVAN',[48,130],kind=0,side=2))),REAR)
        self.assertEqual(pick(state(unit('YABALL',[55,131],side=2))),REAR)
        self.assertEqual(pick(state(unit('YABALL',[55,131],side=2,Online=0))),HOT)
        self.assertEqual(pick(state(unit('E2',[38,142],side=2,kind=0))),HOT)

    def test_keep_fixed_cell_direction_or_outpost(self):
        s=state(unit('NAWEAP',[49,135]))
        self.assertNotEqual(relative(HOME,HOT),relative(HOME,REAR))
        self.assertEqual(pick(s,direction=relative(HOME,HOT)),HOT)
        opts=SimpleNamespace(active={'NAWEAP':'Building'},lanes={},available={},
                             place={'NAWEAP':[HOT,REAR]})
        explicit=dict(op='place',product='NAWEAP',cell=HOT)
        self.assertEqual(Placement().prepare(s,s,[explicit],opts)[0],[explicit])
        s['objects'][0]['id']=1
        s['_outpost']=('NAWEAP',HOT,1)
        self.assertEqual(pick(s),HOT)

    def test_clear_gate_blocked_previews_and_single_legal_site_take_precedence(self):
        first=unit('NAWEAP',[49,135])
        self.assertEqual(pick(state(first,unit('NAPOWR',[39,142]))),HOT)
        self.assertEqual(pick(state(first,cells=[HOT,[169,189]])),HOT)
        self.assertEqual(pick(state(first,cells=[HOT])),HOT)
        s=state(first)
        s['blocked_sites']={'NAWEAP':[REAR]}
        self.assertEqual(pick(s),HOT)
        self.assertIsNone(pick(state(first,cells=[])))

    def test_rejected_site_is_replaced_from_live_candidates(self):
        planner=Placement()
        s=state(unit('NAWEAP',[49,135]))
        self.assertEqual(pick(s,planner),REAR)
        s['frame']+=8
        planner.observe(s,[dict(kind='place_result',product='NAWEAP',completed=False,cell=REAR)])
        self.assertEqual(pick(s,planner),HOT)


if __name__=='__main__':
    unittest.main()
