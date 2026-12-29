"""Local decision tests, no model and no game process required."""
import unittest

from build_policy import building_advice


def obj(code,cell=(50,50),**kw):
    return dict(dict(type=code,cell=cell,kind=3,side=0,hp=100),**kw)


def state(*types):
    return dict(buildable=[dict(type=t,kind=3) for t in types],
                objects=[obj('YACNST')],power=[600,50])


class PolicyTests(unittest.TestCase):
    def test_does_not_touch_true_production_or_other_queue_categories(self):
        s=state('GAPILE','GAWEAP','YAWEAP','YABRCK','GAAIRC','YATECH',
                'YAPOWR','YARIREFN','NASAM','GAPILL')
        for spec in s['buildable']:
            s['objects'].extend([obj(spec['type']),obj(spec['type'])])
        s['buildable'].append(dict(type='XPCV',kind=1))
        self.assertEqual(building_advice(s),{})

    def test_explicit_distractions_are_not_presented_as_real_defences(self):
        types=['YACXST','YATXCH','YAPPXT','GAFWLL','YAGATE_A','YAGATE_B']
        self.assertEqual(set(building_advice(state(*types))),set(types))

    def test_no_power_preserves_passive_defence_and_economy(self):
        s=state('YAGGUN','YARAIL','YAPOWR','GAPILL','GAPOWRUP','GAWEAP')
        s['power']=[140,100]
        self.assertEqual(set(building_advice(s)),{'YAGGUN','YARAIL'})
        s['power']=[150,100]
        self.assertEqual(set(building_advice(s)),{'YARAIL'})
        s['factories']={'Building':{'type':'YAPOWR'}}
        self.assertEqual(building_advice(s),{})

    def test_preparing_first_emergency_air_response(self):
        s=state('YAGGUN','YARAIL','YATECH')
        s['power']=[60,50]
        s['objects'].append(obj('ZEP',cell=(52,55),side=2,kind=1))
        self.assertEqual(set(building_advice(s)),{'YARAIL'})

    def test_local_anti_air_pressure_and_new_base_reopen_budget(self):
        s=state('YAGGUN','YARAIL')
        s['objects'] += [obj('YAGGUN',p) for p in [(55,50),(45,50),(50,55),(50,45)]]
        self.assertEqual(set(building_advice(s)),{'YAGGUN'})
        s['objects'].append(obj('ORCA',(140,140),kind=2,side=2))
        self.assertIn('YAGGUN',building_advice(s))
        s['objects'][-1]['cell']=(55,53)
        self.assertNotIn('YAGGUN',building_advice(s))
        s['objects'][-1]=obj('YACNST',(130,120))
        self.assertNotIn('YAGGUN',building_advice(s))

    def test_actual_probe_allows_fifth_tower_only_until_gap_is_closed(self):
        s=state('YAGGUN')
        s['objects']=[obj('YACNST',(101,72))]
        s['objects'] += [obj('YAGGUN',p) for p in [(103,77),(97,64),(95,72),(105,69)]]
        self.assertNotIn('YAGGUN',building_advice(s))
        s['objects'].append(obj('YAGGUN',(108,76)))
        self.assertIn('YAGGUN',building_advice(s))

    def test_unfillable_gap_does_not_feed_infinite_local_construction(self):
        s=state('YAGGUN')
        s['objects'] += [obj('YAGGUN',(44,49+i)) for i in range(5)]
        self.assertNotIn('YAGGUN',building_advice(s))
        s['objects'].append(obj('YAGGUN',(44,54)))
        self.assertIn('YAGGUN',building_advice(s))

    def test_distant_owned_battery_cannot_exhaust_home_reserve(self):
        s=state('YAGGUN')
        s['objects'] += [obj('YAGGUN',(92+i,45)) for i in range(28)]
        s['objects'].append(obj('ZEP',(58,42),kind=1,side=2))
        self.assertNotIn('YAGGUN',building_advice(s))
        s['objects'].append(obj('YAGGUN',(56,44)))
        self.assertNotIn('YAGGUN',building_advice(s))
        s['objects'].append(obj('YAGGUN',(44,56)))
        self.assertIn('YAGGUN',building_advice(s))
        s['objects'][-2:]=[obj('YAGGUN',(92+i,48)) for i in range(4)]
        self.assertIn('YAGGUN',building_advice(s))

    def test_no_allied_or_dead_towers_and_only_visible_offers(self):
        s=state('YAGGUN')
        s['objects'] += [obj('YAGGUN',side=1),obj('YAGGUN',hp=0)]*20
        self.assertEqual(building_advice(s),{})
        s['objects'] += [obj('YAGGUN')]*28
        self.assertEqual(set(building_advice(s)),{'YAGGUN'})

    def test_do_not_lose_first_air_response_to_ground_saturation(self):
        s=state('GAPILL','NASAM','YAMPSI')
        s['objects'] += [obj('GAPILL')]*14+[obj('YAMPSI')]*2
        self.assertEqual(set(building_advice(s)),{'GAPILL','YAMPSI'})


if __name__=='__main__':
    unittest.main()
