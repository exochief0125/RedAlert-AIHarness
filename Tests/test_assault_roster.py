"""Actual MO 3.3.6 rules and synthetic VERA seat observations, no game window."""
from copy import deepcopy
import unittest

from assault_roster import roster, is_naval
from upgrade_slots import mo_rules


def unit(uid,code,kind=1,**kw):
    return dict(dict(id=uid,type=code,kind=kind,hp=200,side=0,cell=[50,50]),**kw)


class AssaultRosterTests(unittest.TestCase):
    def test_full_roster_not_tactical_first_120_and_never_allies(self):
        s = dict(objects=[unit(i,'HARV',WeaponReady=1) for i in range(120)]
                         +[unit(120+i,'HTNK',WeaponReady=0,CanFireAtTarget=0) for i in range(210)]
                         +[unit(401,'E2',0,side=1),unit(402,'HTNK',side=2),
                           unit(403,'E2',0,side=3),unit(404,'YAGGUN',3),
                           unit(405,'YURI',0,hp=0),unit(406,'DRON',constructing=True)])
        before = deepcopy(s)
        ready,excluded = roster(s,reserved={121,183})
        self.assertEqual({o['id'] for o in ready},set(range(120,330))-{121,183})
        self.assertEqual(excluded,{'采矿':120,'任务占用':2,'未在场或未就绪':2})
        self.assertEqual(s,before)

    def test_combatants_with_support_tags_and_numbered_weapon_slots(self):
        rules = mo_rules()
        self.assertEqual(rules['carrier']['category'],'support')
        self.assertEqual(rules['orca']['isselectablecombatant'],'no')
        self.assertNotIn('primary',rules['sref'])
        self.assertIn('weapon1',rules['sref'])
        codes = ['E1 GGI CLEG TANY GHOST DESO YURI YURIPR DUNE UNDER MOTOR GYRO JUMPJET',
                 'SREF AERO SENT TERA DEST DRED CARRIER AEGIS AKULA LEVI SHARK TARCHIA '
                 'VCARR YAHCR ZEP DISK GOTTER DRON BURA V3 Fv HTK SCAR QUETZ TELE MIND',
                 'ORCA STORM BEAG FORTRESS FOX BLIGHT VENOM SEIZER LIONH']
        objects = [unit(i,t.upper(),kind,WeaponReady=0,Ammo=0,TargetInRange=0)
                   for i,(kind,t) in enumerate((k,c) for k,group in enumerate(codes) for c in group.split())]
        self.assertEqual(roster(dict(objects=objects)),(objects,{}))

    def test_deployed_infantry_remain_available_for_undeploy(self):
        people = [unit(i,t,0,deployed=1,deployment=dict(toggle=True,allowed=True))
                  for i,t in enumerate(('E1','GGI','DESO'))]
        ready,_ = roster(dict(objects=people))
        self.assertEqual(ready,people)
        self.assertTrue(all(u['deployed'] and u['deployment']['toggle'] for u in ready))

    def test_crew_and_armed_transports_are_not_mistaken_for_cargo_only(self):
        fighting = [unit(i,code,PassengerCount=1,TransportSpaceLeft=0)
                    for i,code in enumerate('DRACO CYCL GHTNK BFRT APOC CNTR BOREK ARMA FV STING JACKAL'.split())]
        other = [unit(100,'HTK',PassengerCount=1),unit(101,'SCAR',PassengerCount=2),
                 unit(102,'SHAD'),unit(103,'DRIL'),unit(104,'YHVR'),unit(105,'SEAT')]
        ready,excluded = roster(dict(objects=other+fighting))
        self.assertEqual(ready,fighting)
        self.assertEqual(excluded,{'载客运输':2,'运输':4})

    def test_all_harvesters_engineers_and_noncombat_specialists_excluded(self):
        rules = mo_rules()
        codes = {k.upper() for k,r in rules.items() if r.get('harvester')=='yes' or r.get('engineer')=='yes'}
        self.assertTrue({'HARV','YMIN','UMINW','ENGINEER','YENGINEER'}<=codes)
        codes.update('AMCV SMCV PCV XPCV FMCV YMCV SMIN SPY SBTR ARSO INTRUDER CLAIR REPU '
                     'AMEDIC REJU SDRN SWPR ORCIN MSA QUAD MWF FDRON BOID COYO MAGNET '
                     'HORNET ASW V3ROCKET PDPLANE SPYP'.split())
        objects = [unit(i,t,WeaponReady=1) for i,t in enumerate(sorted(codes))]
        ready,excluded = roster(dict(objects=objects))
        self.assertFalse(ready)
        self.assertEqual(sum(excluded.values()),len(objects))
        self.assertEqual(excluded['工程师'],4)

    def test_naval_uses_naval_flag_not_hover_or_speed(self):
        for code in ('DRED','sub','CARRIER','SHARK','SWORD','DLPh','AKULA','LEVI'):
            self.assertTrue(is_naval(code),code)
        for code in ('KTNK','BOREK','ARMA','JACKAL','YTNK','ZEP','DISK','BEAG','UNKNOWN'):
            self.assertFalse(is_naval(code),code)

    def test_unknowns_require_evidence_not_weapon_cooldown(self):
        objects = [unit(1,'CUSTOM_UNIT',WeaponReady=1),unit(2,'CUSTOM_COMBAT',armed=True),
                   unit(3,'CUSTOM_SUPPORT',can_attack=False),unit(4,'HTNK',armed=False),
                   unit(5,'CUSTOM_MCV',armed=True,deployment=dict(yard=True))]
        ready,excluded = roster(dict(objects=objects))
        self.assertEqual(ready,[objects[1]])
        self.assertEqual(sum(excluded.values()),4)


if __name__=='__main__':
    unittest.main()
