"""Regression coverage for mixed columns with different travel times at a crossing."""
from unittest import TestCase

from column_route import MarchProgress
from raid_target import TargetBook
from strike_wave import StrikeWave
from test_column_route import GRID, obj, people


class DetourProgressTests(TestCase):
    def test_arrived_majority_does_not_hide_the_trailing_column(self):
        troops=people(19,25,110)
        for u in troops:
            u['moving']=0
        s=dict(session='partial',house=1,seat='ally',frame=40,survey={},
               bot=dict(active=True,slot=2,domains=15,human_house=0),
               objects=troops+[obj(1,'YACNST',3,(12,24)),obj(2,'NACNST',3,(100,26),side=2)])
        wave=StrikeWave(GRID)
        book=TargetBook(GRID)
        wave.advance(s,book)
        wave._stage('推进',(58,25))
        team=[u for u in troops if u['id'] in wave.members]
        self.assertGreater(len(team),70)
        for j in range(13):
            for i,u in enumerate(team):
                u.update(cell=[58 if i<43 else 19+j*2,25],moving=int(i>=43))
            s['frame']+=48
            wave.advance(s,book)
        self.assertEqual(wave.phase,'推进')
        self.assertEqual(wave.arrived,43)
        self.assertGreaterEqual(wave.motion.steps,5)
        # All orders still claim movement but the remaining units are now stuck.
        s['frame']+=504
        wave.advance(s,book)
        self.assertIn('受阻',wave.reason)

    def test_few_scouts_cannot_extend_a_stalled_column(self):
        team=people(30,30,80)
        tracker=MarchProgress()
        for n in range(25):
            for i,u in enumerate(team):
                u.update(cell=[30+n*4 if i<8 else 30,30])
            self.assertFalse(tracker.advanced(n*48,team[::-1] if n%2 else team))

    def test_staggered_moves_are_counted_once(self):
        team=people(20,20,80)
        tracker=MarchProgress()
        self.assertFalse(tracker.advanced(0,team))
        for n in range(4):
            for u in team[5*n:5*n+5]:
                u['cell']=[16,20]
            self.assertEqual(tracker.advanced(40*(n+1),team),n==3)
        for u in team[:5]:
            u['cell']=[12,20]
        self.assertFalse(tracker.advanced(200,team))

    def test_old_or_dead_stragglers_do_not_count(self):
        for lost in (False,True):
            team=people(20,20,80)
            tracker=MarchProgress()
            tracker.advanced(0,team)
            for u in team[:13]:
                u['cell']=[20,24]
            self.assertFalse(tracker.advanced(40,team))
            for u in team[13:25]:
                u['cell']=[20,24]
            self.assertFalse(tracker.advanced(80 if lost else 240,team[13:] if lost else team))

    def test_backtracking_same_loop_no_progress_even_with_order_changes(self):
        team=people(22,22,64)
        tracker=MarchProgress()
        for n in range(40):
            for i,u in enumerate(team):
                u['cell']=[(22,22),(17,22),(17,17),(22,17)][(i+n)%4]
            tracker.advanced(n*40,team)
        self.assertEqual(tracker.steps,3)
