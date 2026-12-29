"""Isolated interception checks using the installed MO rules. No engine/HTTP."""
import unittest

from counterbattery import CounterBattery, MAX_GUARDS


def obj(i,t,x,y,side=0,kind=1,**changes):
    row=dict(id=i,type=t,cell=[x,y],side=side,kind=kind,hp=500,max=500,
             mission=5,moving=0,target=None,Ammo=-1)
    row.update(changes)
    return row


def scene(*units):
    return dict(frame=31368,session='offline',house=0,objects=[
        obj(1,'NACNST',45,137,kind=3),obj(2,'NAWEAP',53,135,kind=3),*units])


def attack(s,busy=(),limit=3,battery=None):
    return (battery or CounterBattery()).advance(s,[[45,137]],set(busy),limit)


class Counters(unittest.TestCase):
    def test_close_cyclops_at_vehicle_plant_draws_compatible_free_guards(self):
        # European base, fourth trial. Attacking a vehicle with a sniper
        # is not a substitute for diverting real anti-vehicle fire.
        s=scene(*[obj(10+i,'GGI',50,135+i,kind=0) for i in range(6)],
                obj(76,'GHOST',52,135,kind=0),obj(87,'SNIPE',52,134,kind=0),
                *[obj(50+i,'CYCL',55,135+i,2) for i in range(3)])
        out=attack(s,{10,11})
        self.assertEqual({i for a in out for i in a['units']},{12,13,14,15})
        self.assertEqual(len({a['target'] for a in out}),2)
        self.assertTrue(all(a['op']=='attack' and len(a['units'])<=2 for a in out))
        for enemy in s['objects'][-3:]:
            enemy['cell']=[81,130]
        self.assertFalse(attack(s))

    def test_reconstructed_launcher_and_air_raid_require_different_weapons(self):
        # Reduced 010240 observation at F31368. V3 could already reach the
        # perimeter before it entered the old 15-cell yard radius.
        s=scene(obj(31,'V3',76,134,2,hp=360),obj(32,'GYRO',54,131,2,kind=0,hp=275),
                obj(10,'EMPR',56,132,hp=830,max=1180),obj(11,'EMPR',57,135,hp=712,max=1180),
                obj(12,'EMPR',54,134,hp=982,max=1180),obj(13,'EMPR',57,134,hp=133,max=1180),
                obj(21,'FLAKT',30,150,kind=0),obj(22,'FLAKT',31,150,kind=0),
                obj(23,'FLAKT',30,150,kind=0),obj(24,'E2',50,131,kind=0))
        battery=CounterBattery()
        out=attack(s,battery=battery)
        self.assertEqual({o['target']:set(o['units']) for o in out},{31:{10,11,12},32:{21,22,23}})
        self.assertEqual(battery.reserved,{10,11,12,21,22,23})
        self.assertEqual(battery.summary(),{'截炮':3,'防空':3})
        self.assertTrue(all(o['op']=='attack' and 'cell' not in o for o in out))
        self.assertFalse(attack(s,battery=battery))
        self.assertEqual(len(attack(s,limit=1)),1)
        self.assertFalse(attack(s,limit=0))

    def test_available_weapons_in_each_faction(self):
        for aa in ('FLAKT','GGI','HARP','BANE','FV','YTNK'):
            with self.subTest(aa=aa):
                s=scene(obj(21,'ZEP',55,133,2),obj(20,aa,51,134),
                        obj(25,'E2',55,132,kind=0),obj(26,'CTNK',56,132))
                self.assertEqual(attack(s),[dict(op='attack',units=[20],target=21)])
        for code in ('CTNK','MTNK','LTNK','BANE'):
            with self.subTest(code=code):
                s=scene(obj(21,'CNTR',55,124,2),obj(20,code,55,132))
                self.assertEqual(attack(s),[dict(op='attack',units=[20],target=21)])

    def test_hero_immunity_and_minimum_reach(self):
        s=scene(obj(21,'VOLKOV',55,130,2,kind=0),obj(20,'E2',52,130,kind=0),
                obj(23,'DESOR',53,130,kind=0),obj(24,'FLAKT',54,130,kind=0))
        self.assertEqual(attack(s),[dict(op='attack',units=[20],target=21)])
        self.assertFalse(attack(scene(obj(21,'ZEP',53,130,2),obj(20,'HARP',54,130,kind=0))))
        self.assertFalse(attack(scene(obj(21,'CNTR',53,130,2),obj(20,'DESOR',54,130,kind=0))))

    def test_nearest_dual_role_missiles_stay_available_for_air_raid(self):
        s=scene(obj(3,'V3',54,135,2),obj(4,'ZEP',53,131,2),
                obj(10,'FLAKT',55,135,kind=0),obj(11,'CTNK',49,135))
        self.assertEqual({o['target']:o['units'] for o in attack(s)},{3:[11],4:[10]})

    def test_no_unavailable_or_committed_units_recruited(self):
        states=[dict(Ammo=0),dict(moving=1),dict(target=800),dict(destination=[6,6]),
                dict(deployed=1),dict(shared=True),dict(Transport=4),dict(bunker_id=3),
                dict(PassengerCount=2),dict(constructing=1),dict(MindControlled=1),
                dict(mission=None),dict(hp=0),dict(Online=0),dict(kind=2)]
        s=scene(obj(3,'ZEP',54,128,2),obj(10,'FLAKT',54,130),obj(11,'FLAKT',54,132),
                obj(12,'FLAKT',54,131),obj(13,'FLAKT',54,134),
                obj(91,'NABNKR',50,128,kind=3,bunker_occupant=12),
                *[obj(30+n,'FLAKT',54,130,**flags) for n,flags in enumerate(states)])
        self.assertEqual(attack(s,{10,11}),[dict(op='attack',units=[13],target=3)])
        self.assertFalse(attack(s,{10,11,13}))
        self.assertFalse(attack(dict(s,locked=True)))
        self.assertFalse(attack(dict(s,defeated=True)))

    def test_no_hidden_decoy_missile_or_remote_chase(self):
        for foe in (obj(3,'V3',59,127,2,shared=True),obj(3,'V3',96,134,2),
                    obj(3,'V3ROCKET',52,133,2,kind=2),obj(3,'MIGSPY',52,133,2,kind=2),
                    obj(3,'V3',55,131,1),obj(3,'V3',55,131,2,hp=0),
                    obj(3,'GYRO',59,132,2,kind=0,shared=True)):
            with self.subTest(foe=foe['type']):
                self.assertFalse(attack(scene(foe,obj(10,'EMPR',57,133),obj(11,'FLAKT',54,130))))
        self.assertFalse(attack(scene(obj(3,'V3',76,134,2),obj(10,'EMPR',56,132))))

    def test_accepted_is_not_a_kill_and_rejection_releases_every_guard(self):
        battery=CounterBattery()
        s=scene(obj(3,'V3',58,135,2),obj(10,'EMPR',57,136))
        out=attack(s,battery=battery)
        battery.receipt(out,{'statuses':['Refused']},s['frame'])
        self.assertFalse(battery.reserved)
        self.assertFalse(attack(dict(s,frame=s['frame']+40),battery=battery))
        s['frame']+=100
        out=attack(s,battery=battery)
        self.assertTrue(out)
        battery.receipt(out,{'statuses':['Ok']},s['frame'])
        self.assertEqual(battery.reserved,{10})
        battery.observe(dict(s,frame=s['frame']+8,objects=s['objects'][:2]+s['objects'][3:]))
        self.assertFalse(battery.reserved)

    def test_break_off_only_our_own_unclaimed_order(self):
        for occupied in (set(),{10}):
            battery=CounterBattery()
            s=scene(obj(3,'V3',59,135,2),obj(10,'EMPR',57,136))
            self.assertTrue(attack(s,battery=battery))
            s['objects'][2]['cell']=[93,136]
            s['objects'][3].update(moving=1,target=3)
            s['frame']+=8
            out=attack(s,occupied,battery=battery)
            self.assertEqual(out,[] if occupied else [dict(op='stop',units=[10])])
            self.assertFalse(battery.reserved)

    def test_small_groups_and_seat_isolation(self):
        battery=CounterBattery()
        s=scene(*[obj(i,'EMPR',55,132) for i in range(10,60)],
                *[obj(i,'V3',62,133,2) for i in range(100,105)])
        out=attack(s,battery=battery)
        ids=[i for o in out for i in o['units']]
        self.assertLessEqual(len(ids),MAX_GUARDS)
        self.assertEqual(len(set(ids)),len(ids))
        self.assertTrue(all(len(o['units'])<=4 for o in out))
        battery.observe(dict(s,house=1,frame=1))
        self.assertFalse(battery.reserved)


if __name__=='__main__':
    unittest.main()
