"""MO 3.3.6 local catalog and warhead regressions."""
import unittest

from economy import MINERS
from unit_roles import profile
from upgrade_slots import mo_rules


class TestRoles(unittest.TestCase):
    def test_chemistry_and_psychic_paths(self):
        rules = mo_rules()
        self.assertEqual(rules['yacvlt']['owner'], 'scorpioncell')
        for code, price, tier, needs, roles in (
            ('HARP', 200, 1, 'yabrck', {'armor', 'aa'}),
            ('DUNE', 600, 2, 'yabrck,yapsis', {'inf', 'siege'}),
            ('PLAG', 750, 3, 'yurweap,yacvlt', {'inf', 'siege'}),
            ('SCAV', 1400, 3, 'yurweap,yacvlt', {'inf', 'armor'}),
            ('SCRG', 1050, 3, 'yabrck,yacvlt', {'armor'}),
            ('YURI', 1000, 3, 'yabrck,yatech', {'special', 'support'}),
        ):
            with self.subTest(code=code):
                self.assertEqual(rules[code.lower()]['prerequisite'], needs)
                p = profile(code)
                self.assertEqual((p.cost, p.tier, p.air, p.roles), (price, tier, False, roles))
        self.assertEqual(rules['yuri']['forbiddenhouses'], 'psicorps')
        self.assertEqual(profile('YURIPR').roles, profile('YURI').roles)
        self.assertEqual(profile('MIND').roles, profile('YURI').roles)

    def test_faction_weapons_and_special_projectiles(self):
        for role, codes in {
            'inf': 'E1 E2 INIT KNIGHT HTK YTNK DESO SNIPE SHK BURA',
            'armor': 'HTNK CTNK JTNK STNK QTNK LTNK MTNK KTNK ROACH DRACO COVE APOC EMPR',
            'siege': 'ZEP V3 DRED SREF BASS TARCHIA CNTR APOC ENFO',
            'aa': 'HTK SCAR HARP GGI FLAKT KNIGHT YTNK YAHCR COYO TERA AERO SENT',
            'scout': 'DOG ADOG YDOG',
            'support': 'AMEDIC REJU COYO',
        }.items():
            for code in codes.split():
                with self.subTest(code=code, role=role):
                    self.assertIn(role, profile(code).roles)
        self.assertEqual(profile('FV').roles, {'aa'})  # unloaded IFV has no passengers' weapons
        self.assertNotIn('aa', profile('SHADOW').roles)  # its scanner isn't an anti-air gun
        self.assertNotIn('siege', profile('SCRG').roles)

    def test_expensive_specialists_never_fill_combat_quota(self):
        for code in MINERS:
            self.assertEqual(profile(code).roles, {'miner'})
        combat = {'inf', 'armor', 'siege', 'aa'}
        for code in ('ENGINEER SENGINEER YENGINEER FENGINEER AMCV SMCV PCV XPCV FMCV '
                     'MWF BOID DRIL SHAD LCRF DTRUCK MAD IVAN INTRUDER SPY REJU').split():
            with self.subTest(code=code):
                self.assertFalse(combat & profile(code).roles)
        self.assertGreater(profile('SMCV').cost, profile('SCRG').cost)
        self.assertLess(profile('SMCV').tier, profile('SCRG').tier)

    def test_ground_hover_and_aircraft_are_distinct(self):
        for code in 'ZEP JUMPJET GYRO ORCA BASIL DISK WASP REJU'.split():
            self.assertTrue(profile(code).air, code)
        for code in 'KTNK DUNE HTNK HARP COYO YAHCR YTNK'.split():
            self.assertFalse(profile(code).air, code)

    def test_all_mo_units_return_a_bounded_immutable_profile(self):
        rules = mo_rules()
        allowed = {'inf', 'armor', 'siege', 'aa', 'support', 'miner', 'scout', 'special'}
        for section in ('infantrytypes', 'vehicletypes', 'aircrafttypes'):
            self.assertTrue(rules[section])
            for code in rules[section].values():
                p = profile(code)
                self.assertIsInstance(p.roles, frozenset)
                self.assertTrue(p.roles and p.roles <= allowed, code)
                self.assertIn(p.tier, (1, 2, 3))
                self.assertIsInstance(p.cost, int)
                self.assertGreaterEqual(p.cost, 0)
                self.assertIsInstance(p.air, bool)
        self.assertEqual(profile('  scrg '), profile('SCRG'))
        for code in ('UNKNOWN', 'YAWEAP', 'YAGGUN', None):
            self.assertEqual(profile(code).roles, {'special'})


if __name__ == '__main__':
    unittest.main()
