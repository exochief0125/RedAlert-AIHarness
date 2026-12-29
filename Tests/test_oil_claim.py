"""Exercise oil assignments without a model, launcher or simulation."""
import unittest

from oil_claim import OilClaim


def obj(i,t,side=0,cell=(101,90),kind=0,**kw):
    return dict(dict(id=i,type=t,side=side,cell=list(cell),kind=kind,hp=100,max=100,
                     moving=False,mission=5,target=None),**kw)


def well(i=1,side=3,cell=(112,90),**kw):
    return obj(i,'CAOILD',side,cell,3,**kw)


def engineer(i=20,**kw):
    return obj(i,'YENGINEER',**kw)


def state(*units):
    return dict(session='test',frame=100,house=1,seat='ally',money=5000,commitments=[],
                bot=dict(active=True,slot=2,domains=15,human_house=0),
                objects=[obj(6,'YABRCK',kind=3),*units],factories={},
                buildable=[dict(type='YENGINEER',kind=0,lane='Infantry',cost=300),
                           dict(type='HARP',kind=0,lane='Infantry',cost=200),
                           dict(type='YMIN',kind=1,lane='Vehicle',cost=1400)])


class OilTests(unittest.TestCase):
    def setUp(self):
        self.o=OilClaim()

    def test_direct_capture_and_ownership_confirmation(self):
        s=state(well(),engineer())
        orders=self.o.advance(s)
        self.assertEqual(orders,[dict(op='capture',units=[20],target=1)])
        self.assertEqual(self.o.targets,{1})
        self.assertEqual(self.o.reserved,{20})
        self.o.receipt(orders,{'statuses':['Ok']},100)
        self.assertFalse(self.o.advance(dict(s,frame=116)))
        self.assertEqual(self.o.summary()['我方'],0)
        new=state(well(side=0))
        new['frame']=132
        self.assertFalse(self.o.advance(new))
        self.assertFalse(self.o.reserved)
        self.assertEqual(self.o.summary()['我方'],1)

    def test_prioritize_neutral_parallel_and_exclude_ally(self):
        s=state(well(1,2),well(2,3,(122,90)),well(3,1),well(4,0),engineer(),engineer(21))
        a=self.o.advance(s)
        self.assertEqual([o['target'] for o in a],[2,1])
        self.assertEqual({i for o in a for i in o['units']},{20,21})

    def test_shared_contact_move_then_confirm(self):
        s=state(well(side=2,shared=True),engineer())
        a=self.o.advance(s)
        self.assertEqual(a[0]['op'],'move')
        self.assertNotIn('target',a[0])
        s['frame']+=8
        s['objects'][1]['shared']=False
        s['objects'][2]['moving']=True
        self.assertEqual(self.o.advance(s),[dict(op='capture',units=[20],target=1)])
        s['frame']+=8
        s['objects'][1]['side']=1
        self.assertEqual(self.o.advance(s),[dict(op='stop',units=[20])])
        self.assertFalse(self.o.targets)

    def test_known_but_lost_target_not_a_live_id(self):
        self.o.observe(state(well()))
        self.assertEqual(self.o.advance(dict(state(engineer()),frame=108))[0]['op'],'move')
        s=dict(state(engineer()),frame=116,events=[dict(kind='killed',unit=1)])
        self.assertFalse(self.o.advance(s))
        self.assertFalse(self.o.reserved)
        self.assertFalse(self.o.advance(dict(state(engineer()),session='new')))

    def test_do_not_duplicate_moving_exit_or_race_ally(self):
        s=state(well(),engineer(moving=True,mission=2))
        self.assertFalse(self.o.advance(s))
        s['objects'][2].update(moving=False,mission=5)
        s['objects'].append(engineer(21,side=1,cell=(112,92)))
        self.assertFalse(self.o.advance(dict(s,frame=108)))
        s['objects'].pop()
        self.assertEqual(self.o.advance(dict(s,frame=116))[0]['target'],1)

    def test_recruit_behind_normal_head_once_and_respect_locks_money_and_capacity(self):
        s=state(well())
        s['factories']['Infantry']=dict(type='HARP',queued=3)
        row=dict(head='HARP',tail=[['HARP',200],['HARP',200]],balance=100)
        s['commitments']=[row]
        queue=dict(op='queue',units=[],product='YENGINEER')
        for opts in [dict(blocked={'Infantry'}),dict(limit=0),dict(suspend=True),dict(orders=[queue]),
                     dict(orders=[dict(op='stop',units=[42])]*32),dict(orders=[dict(op='queue',product='HARP')])]:
            self.assertFalse(self.o.advance(s,**opts))
        for values in [dict(money=799),dict(_player_reserve=100),dict(locked=True),dict(defeated=True)]:
            self.assertFalse(self.o.advance(dict(s,**values)))
        self.assertEqual(self.o.advance(dict(s,money=800)),[queue])
        self.assertFalse(self.o.advance(dict(s,frame=120)))
        row['tail'][1]=['YENGINEER',300]
        self.assertFalse(self.o.advance(dict(s,frame=360)))
        row['tail'][1]=['HARP',200]
        self.assertFalse(self.o.advance(dict(s,frame=370,money=2000),orders=[dict(op='queue',product='YMIN')]))
        self.assertEqual(self.o.advance(dict(s,frame=380)),[queue])

    def test_preempt_or_reserve_no_theft(self):
        s=state(well(),engineer())
        self.assertFalse(self.o.advance(s,protected={1}))
        self.assertFalse(self.o.advance(s,protected={20},blocked={'Infantry'}))
        self.assertTrue(self.o.advance(s))
        self.assertFalse(self.o.advance(dict(s,frame=108),suspend=True))
        self.assertFalse(self.o.reserved)
        s['objects'][2].update(target=11,moving=True)
        self.assertFalse(self.o.advance(dict(s,frame=116),blocked={'Infantry'}))
        self.assertFalse(self.o.advance(dict(s,frame=124),orders=[dict(op='capture',units=[90],target=1)]))

    def test_purchased_engineer_uses_exit_before_long_rally_does_not_double_buy(self):
        s=state(well())
        self.assertEqual(self.o.advance(s)[0]['op'],'queue')
        eng=engineer(cell=(102,91),mission=2,moving=True,destination=[107,88])
        s['objects'].append(eng)
        self.assertFalse(self.o.advance(dict(s,frame=228)))
        self.assertEqual(self.o.advance(dict(s,frame=244)),[dict(op='capture',units=[20],target=1)])
        eng['cell']=[107,88]
        self.assertFalse(self.o.advance(dict(s,frame=300)))

    def test_only_actual_derricks_and_only_own_engineers(self):
        s=state(obj(1,'CABANK',3,kind=3),obj(2,'CAOILR',3,kind=3),well(3,1),well(4,hp=0),
                well(5,constructing=True),obj(8,'INIT'),engineer(9,side=1))
        self.assertFalse(self.o.advance(s))
        s['objects'].append(well(10))
        self.assertFalse(self.o.advance(dict(s,frame=108),blocked={'Infantry'}))

    def test_dangerous_road_rejected_and_immediate_pullback(self):
        gun=obj(41,'TESLA',2,(113,90),3)
        s=state(well(1,2,(130,90)),engineer(),gun)
        self.assertFalse(self.o.advance(s))
        s['objects'].pop()
        self.assertTrue(self.o.advance(dict(s,frame=108)))
        s['objects'].append(obj(42,'DOG',2,(130,90)))
        a=self.o.advance(dict(s,frame=116))
        self.assertEqual(a[0]['op'],'move')
        self.assertEqual(a[0]['units'],[20])
        self.assertFalse(self.o.reserved)

    def test_ack_rejection_retries_but_death_has_backoff(self):
        s=state(well(),engineer())
        first=self.o.advance(s)
        self.o.receipt(first,dict(statuses=['Refused']),100)
        self.assertEqual(self.o.advance(dict(s,frame=108)),first)
        self.assertFalse(self.o.advance(dict(state(well()),frame=124)))
        self.assertFalse(self.o.targets)
        self.assertEqual(self.o.advance(dict(state(well()),frame=300))[0]['op'],'queue')

    def test_faction_and_branch_come_from_sidebar(self):
        for code in ('ENGINEER','SENGINEER','YENGINEER','FENGINEER'):
            s=state(well())
            s['buildable'][0]['type']=code
            self.assertEqual(OilClaim().advance(s),[dict(op='queue',units=[],product=code)])
        s['buildable']=[]
        self.assertFalse(self.o.advance(s))


if __name__=='__main__':
    unittest.main()
