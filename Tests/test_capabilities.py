"""Audit the user install's playable roster, keeping map props distinct."""
from unittest import TestCase
from unittest.mock import patch
import json

from audit_abilities import BOOKS, SIDES, inventory, summary
from bot_prompt import compact
from capabilities import capability_brief, commandable_powers, manual_carrier, manual_power_issue, repair_ifv
from mission_memory import MissionMemory
from mo_handbook import TACTICAL_GUIDE
from player_tools import Player, situation
from production import labels
from upgrade_slots import mo_rules


def unit(i, t, kind=0, loaded=0):
    return [i,t,0,0,100,100,0,None,0,-1,loaded,None,kind,0,1,5]


class AbilityTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = mo_rules()
        cls.rows, cls.powers = inventory(cls.rules,labels())
        cls.by_id = {r['型号']:r for r in cls.rows}

    def test_every_registry_entry_once_and_no_missing_links(self):
        expected = {t.upper() for b in BOOKS for t in self.rules[b].values()}
        self.assertEqual(len(self.rows),len(expected))
        self.assertEqual(set(self.by_id),expected)
        self.assertEqual({p['代号'] for p in self.powers},
                         {t.upper() for t in self.rules['superweapontypes'].values()})
        report = summary(self.rows,self.powers)
        self.assertEqual(report['缺失引用'],{})
        self.assertFalse(report['常规候选无中文名'])
        self.assertTrue(all(report['常规候选分类'][side] for side in SIDES))
        self.assertIn('起点和终点',next(p for p in self.powers if p['代号']=='CHRONOSPHERESPECIAL')['条件接口'])

    def test_four_sides_ignore_misleading_owner_and_prefix(self):
        for ids in ('GAPILE NAWEAP YATECH FACNST','ADOG HTK NATBNK SWPR',
                    'ENGINEER SENGINEER YENGINEER FENGINEER'):
            for t,side in zip(ids.split(), SIDES):
                self.assertEqual(self.by_id[t]['阵营'],side)
        self.assertNotEqual(self.by_id['AICLEG']['来源'],'常规候选')

    def test_scripted_crew_exceptions_and_repair(self):
        for t in ('sala','draco','cycl','naut','rava','tractor','yapowr','napris'):
            self.assertFalse(manual_carrier(self.rules[t]))
        for t in ('fv','amc','tengu','sting'):
            self.assertTrue(repair_ifv(self.rules[t], self.rules))
        self.assertFalse(repair_ifv(self.rules['stnk'], self.rules))
        self.assertIn('attack', self.by_id['GHOST']['条件接口'])
        self.assertNotIn('plant_c4',self.by_id['GHOST']['条件接口'])
        self.assertIn('进堡', self.by_id['NATBNK']['条件接口'])
        self.assertIn('NATBNK', TACTICAL_GUIDE)

    def test_missing_rules_do_not_invent_commands(self):
        with patch('capabilities.mo_rules',return_value={}):
            self.assertEqual(capability_brief(dict(我方=[unit(1,'E1')])),{})
        with self.assertRaises(ValueError):
            inventory({},{})

    def test_spies_only_for_visible_spyable_enemy_buildings(self):
        p = dict(我方=[unit(1,'SPY'),unit(2,'CLAIR')],敌方数量={'GAPOWR':2},
                 已发现敌基地=[dict(type='GAPOWR',target=None),dict(type='FACYBR',target=21)])
        self.assertFalse(capability_brief(p))
        p['可锁定敌方ID型号坐标血量']=[[9876,'NANRCT',1,1,800]]
        hint=capability_brief(p)['CLAIR/SPY']
        self.assertIn('NANRCT可尝试断电',hint)
        self.assertNotIn('9876',hint)

    def test_only_live_deployment_options(self):
        p = dict(我方=[unit(1,'SWPR',1),unit(2,'GGI'),unit(3,'ORCIN',1)],
                 已发现敌基地=[dict(type='GAPOWR',target=198)])
        self.assertFalse(capability_brief(p))
        p['当前操作']=dict(非基地车变形ID按型号={'SWPR':[1],'ORCIN':[88]},可切换部署ID=[2])
        tips=capability_brief(p)
        self.assertIn('FASWPR',tips['SWPR'])
        self.assertIn('toggle_deploy',tips['GGI'])
        self.assertNotIn('ORCIN',tips)
        p['我方']=[unit(98,'FAORCI',3)]
        p['当前操作']=dict(可收起建筑ID=[98])
        self.assertIn('undeploy',capability_brief(p)['FAORCI'])

    def test_actual_empty_vehicle_and_bounded_hints(self):
        p=dict(我方=[unit(1,'ENGINEER'),unit(2,'FV',1,1)])
        self.assertFalse(capability_brief(p))
        p['我方'][1][10]=0
        self.assertIn('维修',capability_brief(p)['FV'])
        p['我方']+=[unit(i,t) for i,t in enumerate('GHOST TANY GHTNK BFRT CLAIR E1 DRACO'.split(),3)]
        p['已发现敌基地']=[dict(type='GAPOWR',target=501)]
        self.assertLessEqual(len(capability_brief(p)),4)

    def test_all_power_types_classified_against_manual_and_chrono_rules(self):
        rejected={t for t in self.rules['superweapontypes'].values() if manual_power_issue(t.upper())}
        auto={t for t in self.rules['superweapontypes'].values()
              if self.rules[t].get('sw.autofire') in ('yes','true')
              and self.rules[t].get('sw.manualfire') in ('no','false')}
        pairs={t for t in self.rules['superweapontypes'].values()
               if self.rules[t]['type'] in ('chronosphere','chronowarp')}
        self.assertEqual(rejected,auto|pairs)
        self.assertEqual((len(auto),len(pairs)),(17,6))
        self.assertFalse(manual_power_issue('MissionDefinedSpecial'))

    def test_ineligible_powers_explained_but_not_offered_or_accepted(self):
        types=['ChronoSphereSpecial','PostLiftSpecial','CraneSpecial','ReproCashFix',
               'IronCurtainSpecial','PsychicDominatorSpecial','GenericMissionPower']
        sw=[dict(type=t,ready=int(i!=5),charge=99 if i==5 else 100) for i,t in enumerate(types)]
        s=dict(session='powers',frame=100,seat='ally',house=1,objects=[],money=1000,power=[100,10],
               bot=dict(active=True,slot=2,domains=15,human_house=0),factories={},buildable=[],
               superweapons=sw)
        history=[dict(kind='super_ready',frame=100,product=t) for t in types[:5]]
        p=json.loads(situation(dict(briefing='launch'),s,MissionMemory(),{},[],history))
        self.assertEqual(sw[4:],commandable_powers(sw))
        self.assertEqual(p['超武'],sw[4:])
        self.assertEqual(p['近期事件'],history[4:])
        live=json.loads(compact(p))
        self.assertIn('不可点选',live['本局能力'])
        self.assertEqual(len(sw),7)
        orders,errors,_=Player().compile(s,s,[dict(op='superweapon',units=[],product=t,cell=[20,20])
                                               for t in types])
        self.assertEqual([o['product'] for o in orders],[types[4],types[6]])
        self.assertEqual([n for n,_ in errors],[0,1,2,3,5])
        self.assertIn('终点',errors[0][1])
        self.assertIn('自动',errors[2][1])
        self.assertEqual(errors[-1][1],'超武未就绪')
