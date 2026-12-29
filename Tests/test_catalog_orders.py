"""MO 3.3.6 command matrix for synthetic legal offers, not an in-game outcome test."""
from collections import Counter
from unittest import TestCase

from audit_abilities import BOOKS, SIDES, inventory
from capabilities import manual_power_issue
from production import BotPlayer, labels
from upgrade_slots import mo_rules


def unit(i,t,kind,**kw):
    return dict(dict(id=i,type=t,kind=kind,side=0,hp=100,max=100,cell=[75,76],moving=0,
                     target=None,mission=5,deployed=0,PassengerCount=0),**kw)


def seat(*objects):
    return dict(session='matrix',frame=100,seat='ally',house=1,buildable=[],factories={},
                bot=dict(active=True,slot=2,domains=15,human_house=0),objects=list(objects),
                money=50000,power=[4000,250],ack=None,superweapons=[])


class CatalogOrderTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules=mo_rules()
        cls.rows,cls.powers=inventory(cls.rules,labels())

    def test_every_regular_offer_and_expected_defer_reason(self):
        yards=dict(zip(SIDES,('GACNST','NACNST','YACNST','FACNST')))
        stats=Counter()
        for row in self.rows:
            if row['来源']!='常规候选':
                continue
            t=row['型号']
            with self.subTest(product=t):
                r=self.rules[t.lower()]
                kind=list(BOOKS.values()).index(row['分类'])
                s=seat(unit(1,yards[row['阵营']],3,yard=True),unit(2,'GAAIRC',3),
                       unit(3,'NAAIR',3),unit(4,'YAAIRF',3))
                if 'powersupbuilding' in r:
                    s['objects'].append(unit(5,r['powersupbuilding'].upper(),3,upgrades=[]))
                if t=='NATBNK':
                    s['objects'].append(unit(6,'LTNK',1,bunkerable=True,bunker_id=0))
                lane=('Infantry','Vehicle','Aircraft','Building')[kind]
                if r.get('naval')=='yes' and kind==1:
                    lane='Ship'
                if kind==3 and r.get('buildcat')=='combat':
                    lane='Defense'
                s['buildable']=[dict(type=t,kind=kind,lane=lane,cost=int(r.get('cost',0)))]
                orders,errors,_=BotPlayer().compile(s,s,[dict(op='queue',product=t,units=[])])
                hold=row['策略暂缓']
                stats[hold]+=1
                if hold:
                    self.assertFalse(orders)
                    self.assertIn('假建筑' if hold=='假建筑' else '围墙',errors[0][1])
                else:
                    self.assertFalse(errors)
                    self.assertEqual(orders[0]['product'],t)
        self.assertEqual(stats,{'':303,'假建筑':3,'门墙需连续布局':10})

    def test_deploy_toggle_and_fold_matrix(self):
        stats=Counter()
        for row in self.rows:
            t=row['型号']
            r=self.rules[t.lower()]
            kind=list(BOOKS.values()).index(row['分类'])
            if kind==3 and r.get('undeploysinto'):
                s=seat(unit(1,t,kind,can_undeploy=True))
                action='undeploy'
            elif kind in (0,1) and 'deploy' in row['条件接口']:
                deploy=dict(allowed=True,toggle=r.get('deployer')=='yes')
                if r.get('deploysinto') not in (None,'none'):
                    deploy=dict(allowed=True,into=r['deploysinto'].upper(),yard=r['deploysinto'].endswith('cnst'))
                s=seat(unit(1,t,kind,deployment=deploy))
                action='toggle_deploy' if kind==0 else 'deploy'
            else:
                continue
            with self.subTest(unit=t,action=action):
                orders,errors,_=BotPlayer().compile(s,s,[dict(op=action,units=[1])])
                self.assertFalse(errors)
                self.assertEqual(orders[0]['op'],action)
                stats[action]+=1
        self.assertEqual(stats['undeploy'],17)
        self.assertEqual(stats['deploy']+stats['toggle_deploy'],81)

    def test_all_support_names_are_handled_even_if_engine_reports_ready(self):
        sent=0
        for row in self.powers:
            t=row['代号']
            s=seat()
            s['superweapons']=[dict(type=t,ready=1,charge=100)]
            with self.subTest(power=t):
                orders,errors,_=BotPlayer().compile(s,s,[dict(op='superweapon',cell=[15,20],units=[],product=t)])
                if manual_power_issue(t):
                    self.assertFalse(orders)
                    self.assertEqual(errors[0][1],row['条件接口'])
                else:
                    self.assertFalse(errors)
                    self.assertEqual(orders[0]['product'],t)
                    sent+=1
        self.assertEqual(sent,112)
