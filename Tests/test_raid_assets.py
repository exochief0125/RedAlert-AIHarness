"""Read MO 3.3.6's own rules and exercise the seat-side engineering choices."""
import unittest

from raid_assets import ENGINEERS, CARRIERS, capacity, pick, product, prerequisite
from upgrade_slots import mo_rules


def offer(t,kind=1,**changes):
    return dict(dict(type=t,kind=kind,lane=('Infantry','Vehicle','Aircraft','Building')[kind]),**changes)


def unit(i,t,kind=1,**changes):
    return dict(dict(id=i,type=t,side=0,kind=kind,cell=[90+i,90],hp=150,
                     PassengerCount=0,TransportSpaceLeft=capacity(t)),**changes)


class RaidAssetsTests(unittest.TestCase):
    def test_engineers_match_actual_rules(self):
        rules = mo_rules()
        actual = {t.upper() for t in rules['infantrytypes'].values() if rules[t].get('engineer')=='yes'}
        self.assertEqual(ENGINEERS,actual)
        self.assertEqual(len(ENGINEERS),4)
        for t in ENGINEERS:
            row = rules[t.lower()]
            self.assertEqual(int(row['size']),1)
            self.assertEqual(row['prerequisite'],'barracks')
            self.assertEqual(product(dict(buildable=[offer(t,0)]),'engineer'),t)

    def test_carriers_admit_engineers_not_just_special_drivers(self):
        rules = mo_rules()
        for t in CARRIERS:
            with self.subTest(t=t):
                self.assertIn(t.lower(),rules['vehicletypes'].values())
                row = rules[t.lower()]
                self.assertGreaterEqual(int(row['sizelimit']),1)
                self.assertEqual(capacity(t),int(row['passengers']))
                self.assertGreater(capacity(t),0)
                self.assertNotIn(row['movementzone'],('fly','water'))
                self.assertNotEqual(row.get('naval'),'yes')
                self.assertNotEqual(row.get('explodes'),'yes')
                for key in ('initialpayload.types','passengers.allowed','passengers.disallowed'):
                    self.assertNotIn(key,row)
        self.assertEqual(rules['draco']['passengers.allowed'],'dracod')
        self.assertEqual(rules['cycl']['passengers.allowed'],'cycl_1')
        self.assertEqual(rules['ghtnk']['initialpayload.nums'],'3')
        for t in ('XPCV','LCRF','SAPC','YHVR','SEAT','NAUT','SHAD','SALA','SUNB',
                  'DRACO','CYCL','GHTNK','RAVA','CHRP','TRACTOR','SBOOMCAR','UNKNOWN'):
            self.assertEqual(capacity(t),0)
            self.assertIsNone(pick(dict(objects=[unit(1,t)]),'carrier'))
            self.assertIsNone(product(dict(buildable=[offer(t)]),'carrier'))

    def test_preferred_single_vehicle_or_larger_actual_offer(self):
        for fleet,expected,large in [
                (('FV','BFRT'),'FV','BFRT'),(('AMC',),'AMC',None),(('TENGU',),'TENGU',None),
                (('HTK','BOREK'),'HTK','BOREK'),(('SCAR','BOREK'),'SCAR','SCAR'),
                (('HTK','ARMA'),'HTK','ARMA'),(('STNK','STING','DRIL'),'STING','DRIL'),
                (('DRACO','CYCL','JACKAL','GHTNK'),'JACKAL',None)]:
            with self.subTest(fleet=fleet):
                s = dict(buildable=[offer(t) for t in fleet])
                self.assertEqual(product(s,'carrier',preferred='HTK'),expected)
                self.assertEqual(product(s,'carrier',preferred='HTK',minimum=3),large)
        self.assertEqual(capacity('HTK'),2)
        self.assertEqual(capacity('SCAR'),3)
        self.assertEqual(capacity('BOREK'),6)
        self.assertEqual(capacity('ARMA'),8)
        s = dict(buildable=[offer('HTK',cost=550),offer('SCAR',cost=600)])
        self.assertEqual(product(s,'carrier',preferred='SCAR'),'SCAR')
        self.assertEqual(product(s,'carrier',preferred='HTK',minimum=3),'SCAR')

    def test_pick_only_own_living_empty_and_available(self):
        objects = [unit(1,'HTK',side=1),unit(2,'HTK',hp=0),unit(3,'HTK',PassengerCount=1),
                   unit(4,'BOREK',TransportSpaceLeft=0),unit(5,'DRIL',deployed=True),
                   unit(6,'HTK',constructing=True),unit(7,'BOREK',kind=0),
                   unit(8,'HTK',side=2),unit(9,'HTK',shared=True)]
        s = dict(objects=objects)
        self.assertIsNone(pick(s,'carrier'))
        objects.extend([unit(10,'SCAR'),unit(11,'HTK'),unit(12,'BOREK')])
        self.assertEqual(pick(s,'carrier',[100,90])['id'],10)
        self.assertEqual(pick(s,'carrier',[100,90],preferred='HTK')['id'],11)
        self.assertEqual(pick(s,'carrier',[100,90],exclude={10},preferred='HTK',minimum=3)['id'],12)
        self.assertIsNone(pick(s,'carrier',exclude={10,11,12}))
        objects.extend([unit(14,'ENGINEER',0,side=1),unit(15,'YENGINEER',0)])
        self.assertEqual(pick(s,'engineer')['id'],15)

    def test_factory_recovery_for_all_factions(self):
        for yard,power,refinery,infantry,vehicle in (
                ('GACNST','GAPOWR','GAREFN','GAPILE','GAWEAP'),
                ('NACNST','NAPOWR','NAREFN','NAHAND','NAWEAP'),
                ('YACNST','YAPOWR','YARIREFN','YABRCK','YAWEAP'),
                ('FACNST','FATRAP','FAREFN','FABARR','FAWEAP')):
            with self.subTest(yard=yard):
                s = dict(objects=[unit(1,yard,3)],buildable=[offer(t,3) for t in (power,refinery,infantry)])
                self.assertEqual(prerequisite(s,'engineer'),infantry)
                self.assertEqual(prerequisite(s,'carrier'),power)
                s['objects'].append(unit(2,power,3))
                self.assertEqual(prerequisite(s,'carrier'),refinery)
                s['objects'].append(unit(3,refinery,3))
                s['factories'] = {'Building':dict(type=vehicle,ready=1)}
                self.assertEqual(prerequisite(s,'carrier'),vehicle)
                s['objects'].append(unit(4,vehicle,3,constructing=True))
                self.assertIsNone(prerequisite(s,'carrier'))
                s['objects'].append(unit(5,infantry,3))
                self.assertIsNone(prerequisite(s,'engineer'))

    def test_research_for_three_only_when_needed_and_possible(self):
        for yard,plant,small,tech in [('YACNST','YAWEAP','STING','YAPSIS'),
                                      ('NACNST','NAWEAP','HTK','NARADR'),
                                      ('GACNST','GAWEAP','TENGU','GASCPF')]:
            s = dict(objects=[unit(1,yard,3),unit(2,plant,3)],buildable=[offer(small),offer(tech,3)])
            self.assertIsNone(prerequisite(s,'carrier'))
            self.assertEqual(prerequisite(s,'carrier',minimum=3),tech)
        s = dict(objects=[unit(1,'FACNST',3)],buildable=[offer('FAWEAP',3),offer('GHTNK')])
        self.assertIsNone(prerequisite(s,'carrier',minimum=3))


if __name__=='__main__':
    unittest.main()
