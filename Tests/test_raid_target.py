"""Synthetic visible-seat snapshots. No engine, map files, or local model."""
import unittest

from battle_map import Grid, region
from raid_target import TargetBook, MAX_AGE

GRID=Grid(width=100,left=2,top=2,w=96,h=55)


def building(uid,code='NACNST',at=(50,50),**overrides):
    return dict(dict(id=uid,type=code,kind=3,side=2,hp=100,cell=GRID.raw(list(at))),**overrides)


def frame(n,*objects,**overrides):
    return dict(dict(frame=n,objects=list(objects),session='same',house=1),**overrides)


class RaidTargetTests(unittest.TestCase):
    def setUp(self):
        self.book=TargetBook(GRID)

    def test_target_codes_only_real_enemy_structures(self):
        for i,(kind,code) in enumerate(dict(yard='FACNST',factory='YAWEAPB',power='NANRCT',
                barracks='FABARR',refinery='YARIREFN',oil='CAOILD',tech='NATECHC').items()):
            with self.subTest(kind=kind):
                s=frame(i,building(1,code,side=0),building(2,code,side=1),
                        building(3,code,side=3 if kind!='oil' else 1),
                        building(4,code,hp=0),building(5,code,kind=1),
                        building(6,code,constructing=True),building(7,code))
                self.assertEqual(self.book.choose(s,kind)['id'],7)
        s=frame(8,building(7,'YACXST'),building(8,'YATXCH'),building(9,'GAROD'))
        for kind in ('yard','tech','power','anything'):
            self.assertIsNone(self.book.choose(s,kind))

    def test_neutral_oil_can_be_acquired_then_is_retired(self):
        s=frame(10,building(1,'CAOILD',side=3))
        self.book.observe(s)
        self.assertTrue(self.book.choose(s,'oil')['current'])
        s=frame(11,building(1,'CAOILD',side=0))
        self.assertIsNone(self.book.choose(s,'oil'))
        self.assertIsNone(self.book.choose(frame(12),'oil'))

    def test_personal_sight_over_shared_and_nearest_when_both_visible(self):
        anchor=GRID.raw([15,20])
        near=building(2,at=(12,18))
        far=building(1,at=(90,80))
        s=frame(5,dict(near,shared=True),far)
        self.assertEqual(self.book.choose(s,'yard',anchor=anchor)['id'],1)
        shared=self.book.choose(s,'yard',(20,20))
        self.assertFalse(shared['current'])
        self.assertTrue(shared['shared'])
        self.assertEqual(shared['last_seen'],5)
        self.assertIsNone(self.book.choose(s,'yard',(50,50)))
        s=frame(6,near,far)
        hit=self.book.choose(s,'yard',anchor=anchor)
        self.assertEqual(hit['id'],2)
        self.assertTrue(hit['current'])
        hit['cell'][0]=0
        self.assertEqual(self.book.choose(s,'yard',anchor=anchor)['cell'],GRID.raw([12,18]))

    def test_reacquire_lost_contact_or_forget_on_evidence(self):
        u=building(3)
        self.book.observe(frame(5,u))
        fog=frame(10,survey={'explored':[u['cell']]})
        old=self.book.choose(fog,'yard')
        self.assertEqual((old['last_seen'],old['current']),(5,False))
        self.assertTrue(self.book.choose(frame(11,u),'yard')['current'])
        self.assertIsNone(self.book.choose(frame(12,events=[dict(kind='killed',unit=3)]),'yard'))
        self.book.observe(frame(13,u))
        self.assertIsNone(self.book.choose(frame(14,building(4,'YDOG',side=0,kind=0)),'yard'))

    def test_rewind_seat_session_and_age_clear_memory(self):
        for s in (frame(9),frame(12,house=2),frame(12,session='restart'),frame(11+MAX_AGE)):
            self.book.observe(frame(10,building(1)))
            self.assertIsNone(self.book.choose(s,'yard'))

    def test_scout_prefer_frontier_then_skip_already_visited(self):
        a,b=GRID.raw([14,20]),GRID.raw([60,45])
        deep=GRID.raw([50,50])
        survey=dict(stride=4,explored=[[x-4,y] for x,y in (a,b)],unknown=[a,deep,b])
        s=frame(1,survey=survey)
        self.assertEqual(self.book.scout_cell(s,(50,50)),b)
        self.assertEqual(self.book.scout_cell(s,(50,50),skip={tuple(b)}),deep)
        self.assertEqual(self.book.scout_cell(s,(),GRID.raw([20,24]),set()),a)
        self.assertIsNone(self.book.scout_cell(s,skip=set(map(tuple,(a,b,deep)))))

    def test_scout_uses_only_seen_enemy_base_clues_and_passable_samples(self):
        a,b=GRID.raw([20,20]),GRID.raw([80,80])
        survey=dict(unknown=[a,b,[0,0]])
        s=frame(5,building(1,'NAREFN',at=(78,78)),survey=survey)
        self.assertEqual(self.book.scout_cell(s),b)
        survey['terrain']=[b+[0,0,0,0,1,0,0]]
        self.assertEqual(self.book.scout_cell(s),a)
        self.assertIsNone(self.book.choose(s,'yard'))
        self.assertEqual(self.book.scout_cell(frame(6),(20,20)),a)
        self.assertIsNone(TargetBook(None).scout_cell(s))


if __name__=='__main__':
    unittest.main()
