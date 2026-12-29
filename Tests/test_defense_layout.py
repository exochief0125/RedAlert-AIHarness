"""Seat-local tower scorer tests. No game process or network required."""
import unittest
from unittest.mock import patch

from defense_layout import DIRECTIONS, choose_defense, defense_summary


def unit(t,cell,side=0,kind=3,**kw):
    return dict(type=t,cell=cell,side=side,kind=kind,hp=500,**kw)


class DefenseTests(unittest.TestCase):
    def setUp(self):
        self.objects=[unit('YACNST',[100,100])]
        self.s=dict(objects=self.objects)
        self.ring=[[106,94],[108,100],[106,106],[100,108],
                   [94,106],[92,100],[94,94],[100,92]]

    def pick(self,cells,direction='左',product='YAGGUN'):
        return choose_defense(self.s,product,direction,cells)

    def test_screen_directions(self):
        for t in ('YAGGUN','GAPILL','TESLA','GTGCAN'):
            for i,d in enumerate(DIRECTIONS):
                self.assertEqual(self.pick(self.ring,d,t),self.ring[i])

    def test_repeated_heading_spreads_fire(self):
        cells=self.ring.copy()
        for i in range(4):
            cell=self.pick(cells)
            cells.remove(cell)
            self.objects.append(unit('YAGGUN',cell))
        counts=defense_summary(self.s)['主基地']['各向炮塔数']
        self.assertEqual(len(counts),4)
        self.assertEqual(counts['左'],1)
        self.assertEqual(counts['右'],1)

    def test_ground_threat_and_flying_threat(self):
        cells=[[94,106],[106,94]]
        self.objects.append(unit('MTNK',[108,92],side=2,kind=1))
        self.assertEqual(self.pick(cells),cells[1])
        self.objects.pop()
        self.objects.append(unit('ORCA',[108,92],side=2,kind=2))
        self.assertEqual(self.pick(cells,product='NASAM'),cells[1])
        self.assertEqual(self.pick(cells,product='GAPILL'),cells[0])

    def test_other_yard_gives_second_base_a_defense(self):
        self.objects.extend([unit('YACNST',[160,100]),unit('YAGGUN',[94,106])])
        cells=[[95,105],[154,106]]
        self.assertEqual(self.pick(cells),cells[1])
        self.assertIn('分基地1',defense_summary(self.s))

    @patch('defense_layout.mo_rules',return_value={'yaweap':{'factory':'unittype'}})
    def test_avoid_exit(self,_):
        self.objects.append(unit('YAWEAP',[93,105]))
        cells=[[94,106],[106,94]]
        self.assertEqual(self.pick(cells),cells[1])

    def test_avoid_ally_and_never_invent_sites(self):
        self.objects.append(unit('GACNST',[140,100],side=1))
        cells=[[141,100],[94,106]]
        self.assertIs(self.pick(cells,'右下'),cells[1])
        self.assertIs(self.pick(cells[:1]),cells[0])
        self.assertIsNone(self.pick([]))
        for t in ('GAFWLL','YACVLT','YAYARD','YAPOWR','YATXCH'):
            self.assertIsNone(self.pick(cells,product=t))

    def test_cluster_to_the_left_cannot_protect_the_yard(self):
        self.objects[:]=[unit('YACNST',[101,72])]
        for p in [[95,85],[93,87],[83,83],[80,84],[83,85],[85,96],[81,96],[81,94]]:
            self.objects.append(unit('YAGGUN',p))
        report=defense_summary(self.s)['主基地']
        self.assertEqual(report['各向炮塔数'],{'左':8})
        self.assertEqual(report['对地缺口'],'全部')
        self.assertEqual(self.pick([[83,84],[107,66],[154,96]]),[107,66])

    def test_retry_wont_spill_to_an_ally_and_remote_only_returns_control(self):
        from placement import Placement
        home,remote=[106,94],[140,70]
        factory=dict(type='YAGGUN',ready=1,sites=[home,remote])
        self.s.update(frame=64,session='local',factories={'Defense':factory})
        bot=Placement()
        bot.sync(self.s)
        bot.plans['Defense']=('YAGGUN','右')
        bot.attempts['YAGGUN']={tuple(home):32}
        self.assertEqual(bot.advance(self.s)[0]['cell'],home)
        factory['sites']=[remote]
        self.assertEqual(bot.advance(self.s),[])
        self.assertIn('Defense',bot.plans)
        self.s['frame']+=96
        self.assertEqual(bot.advance(self.s),[])
        self.assertNotIn('Defense',bot.plans)

    def test_fixed_orders_and_new_game_snapshot_cover_all_bearings(self):
        from placement import Placement
        self.objects[:]=[unit('YACNST',[101,72]),unit('YAPOWR',[97,71]),unit('YABRCK',[100,68])]
        sites=[[103,77],[97,64],[95,72],[106,72],[105,64],[80,104]]
        factory=dict(type='YAGGUN',ready=1,sites=sites)
        self.s.update(frame=80,session='local',factories={'Defense':factory})
        bot=Placement()
        bot.sync(self.s)
        for _ in range(5):
            bot.plans['Defense']=('YAGGUN','左下')
            cell=bot.advance(self.s)[0]['cell']
            sites.remove(cell)
            self.objects.append(unit('YAGGUN',cell))
            self.s['frame']+=500
        summary=defense_summary(self.s)['主基地']
        self.assertEqual(len(summary['各向炮塔数']),5)
        self.assertEqual((summary['对地缺口'],summary['防空缺口']),('无','无'))


if __name__=='__main__':
    unittest.main()
