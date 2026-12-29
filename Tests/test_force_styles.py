"""Offline production decisions on actual MO rule profiles and legal sidebars."""
import unittest

from force_styles import style_weights
from mass_assault import BATCH, ColumnPlan
from test_force_plan import seat
from test_strike_wave import HOME, obj
from unit_roles import profile


SCORPION = 'INIT SCRG BRUTE HARP DUNE VIRUS YURI/QTNK SCAV TRIKE YTNK STING PLAG'


def plan(options=SCORPION, existing='', threat=None):
    s=seat()
    lines=[r.split() for r in options.split('/')]
    s['buildable']=[dict(type=t,kind=k,cost=profile(t).cost)
                    for k,row in enumerate(lines) for t in row]
    s['objects'].extend(obj(i,t,int(t in lines[1]),HOME)
                        for i,t in enumerate(existing.split(),10))
    p=ColumnPlan()
    p.observe(s)
    p.threat.update(threat or {})
    return p


def pick(p, line='Vehicle', budget=500000):
    return p._choose(line,p._rates(),budget,p.army)


class StyleTest(unittest.TestCase):
    def test_scorpion_buys_different_followups_at_the_same_strength(self):
        for threat,role,escort in [('inf','inf','PLAG'),('armor','armor','SCAV'),
                                    ('aa','aa','YTNK'),('fort','siege','PLAG')]:
            with self.subTest(threat=threat):
                p=plan(existing='SCAV '*10,threat={threat:45})
                self.assertIn(role,profile(pick(p,'Infantry')).roles)
                self.assertEqual(pick(p),escort)

    def test_held_front_takes_precedence_over_remote_contacts(self):
        p=plan(existing='SCAV '*10,threat={'armor':45})
        p.local.update(fort=30)
        self.assertEqual(pick(p),'PLAG')
        p.emergency=True
        self.assertEqual(pick(p),'SCAV')

    def test_unlocked_branches_respect_lanes_and_real_prices(self):
        for menu in ('E2 FLAKT/JTNK', 'E2 FLAKT SHOCK/HTNK TTNK V3',
                     'E2 FLAKT SHK DESOR/CTNK EMPR','E1 GGI/KTNK BFRT VCARR',
                     'KNIGHT BANE/CYCL PROME TERA', 'INIT HARP/STNK SHADOW DEVO'):
            with self.subTest(menu=menu):
                p=plan(menu)
                for line in ('Infantry','Vehicle'):
                    offers={t for t in p.candidates if p.options[t]==line}
                    budget=min(p.prices[t] for t in offers)*BATCH
                    t=pick(p,line,budget)
                    self.assertIn(t,offers)
                    self.assertLessEqual(p.prices[t]*BATCH,budget)

    def test_early_latin_and_later_battery(self):
        earlier=plan('E2 FLAKT/JTNK','JTNK '*10,{'inf':30})
        self.assertEqual(pick(earlier,'Infantry'),'E2')
        self.assertEqual(pick(earlier),'JTNK')
        later=plan('E2 FLAKT MOTOR/JTNK BURA APOC','JTNK '*10,{'fort':30})
        self.assertEqual(pick(later),'BURA')

    def test_complement_is_not_a_permanent_bonus_or_a_new_unlock(self):
        incomplete=plan(existing='SCAV '*10)
        paired=plan(existing='SCAV '*10+'PLAG '*10)
        pool=['PLAG','YTNK']
        before=style_weights(incomplete,pool,BATCH)
        after=style_weights(paired,pool,BATCH)
        self.assertEqual(set(before),set(pool))
        self.assertGreater(before['PLAG'],after['PLAG'])
        self.assertEqual(after['PLAG'],1)

    def test_current_preference_survives_ordinary_weighting(self):
        p=plan(existing='SCAV '*10,threat={'fort':30})
        p.prefer['QTNK']=p.frame+300
        self.assertEqual(pick(p),'QTNK')


if __name__=='__main__':
    unittest.main()
