"""Read-only question context, using the same map grid and labels as the seat."""
import copy
import json
import unittest

from battle_map import Grid
from chat_intel import snapshot


GRID = Grid(120, 2, 2, 100, 100)


def unit(side, code, point, kind=3, **attrs):
    return dict(side=side, type=code, kind=kind, cell=GRID.raw(point), hp=100, **attrs)


class ChatIntelTests(unittest.TestCase):
    def setUp(self):
        self.s = dict(frame=46512, money=1242140, power=[2560,2365],
                      objects=[unit(0,'YACNST',[50,50]), unit(1,'GACNST',[60,50]),
                               unit(1,'NACNST',[80,30],computer_ally=True),
                               unit(2,'ZEP',[70,50],kind=1,shared=True),
                               unit(3,'CAOILD',[10,90])],
                      factories={'Infantry':dict(type='E1',queued=10,ready=True,sites=[[99,91]])})
        self.p = dict(地图索引=dict(bounds=vars(GRID)),经济=dict(矿车数=3,在产实际欠款=650),
                      任务='保卫基地',实时任务情报=dict(目标公告=[[15,'拦截运输车']]),
                      本局累计=dict(排产受理件数={'E1':10}),分批待送={'步兵':['E1',5]})

    def ask(self, question='', rows=()):
        result = snapshot(self.s,self.p,'保卫基地',dict(观测帧=45512,建议='扩建'),rows,question)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False).encode()),4500)
        return result

    def test_complete_counts_even_if_tactical_rows_are_truncated(self):
        self.s['objects'] += [unit(0,'E1',[40,45],kind=0) for _ in range(140)]
        self.s['objects'] += [unit(0,'YAGGUN',[45,55]) for _ in range(28)]
        self.s['objects'] += [unit(0,'YAGGUN',[45,56],constructing=True),
                              dict(unit(0,'YAGGUN',[45,50]),hp=0),
                              unit(1,'YAGGUN',[50,52]),unit(1,'YAGGUN',[71,25],computer_ally=True)]
        self.p['我方'] = []
        data = self.ask('加特林机炮有多少？')
        self.assertEqual(data['加特林机炮(YAGGUN)']['在场数'],
                         dict(我方=28,玩家=1,电脑盟友=1,敌方=0,中立=0))
        self.assertEqual(data['在场兵车空建筑']['我方'],[140,0,0,29])
        self.assertEqual(data['共享敌方对象数'],1)

    def test_player_relative_and_world_coordinates(self):
        data = self.ask('我基地右边有什么？')
        self.assertEqual(data['建造厂位置']['玩家'],[['B2中',60,50]])
        self.assertEqual(data['我方首基地在玩家首基地的方向'],'左')
        self.assertEqual(data['玩家首基地最近可见敌情'][1:],['右','B3右',70,50,'共享'])
        self.assertIn('玩家首基地',data['所问区域']['范围'])
        self.assertIn(['敌方','基洛夫飞艇',1],data['所问区域']['常见对象'])
        for query in ('地图左下角有什么？','[10，90]附近是什么？'):
            self.assertEqual(self.ask(query)['所问区域']['观测对象数'],1)

    def test_finances_task_and_queue_are_separate_from_outcomes(self):
        before = copy.deepcopy((self.s,self.p))
        rows = [(46504,'受理','移动 1 个单位 → '+','.join(map(str,GRID.raw([60,50])))),
                (46504,'受理','集火 → #190372'),(46504,'异常','无关错误')]
        data = self.ask('刚才下令了吗？',rows)
        self.assertEqual(data['资金'],1242140)
        self.assertEqual(data['电力余量'],195)
        self.assertEqual(data['经济']['在产实际欠款'],650)
        self.assertEqual(data['目标公告'],[[15,'拦截运输车']])
        self.assertEqual(data['在产']['步兵']['状态'],'首件待出厂')
        self.assertEqual(data['在产']['步兵']['含首件排队数'],10)
        self.assertEqual(data['本局累计'],self.p['本局累计'])
        self.assertIn('[60, 50]',data['近期活动'][0][-1])
        for text in ('190372','无关错误','sites'):
            self.assertNotIn(text,str(data))
        self.assertEqual(before,(self.s,self.p))

    def test_offer_and_progress_survive_large_reports_and_empty_roster(self):
        self.s.update(buildable=[dict(type='ZEP',lane='Vehicle',cost=2400),
                                 dict(type='DESO',lane='Infantry',cost=950)])
        self.s['objects'].extend([unit(0,t,[49,50]) for t in ('NAWEAP','NAHAND','NATECHC')])
        self.p['混编与出击']={'主力':'大部队'*1500}
        self.s['factories']['Vehicle']=dict(type='APOC',queued=6,progress=55)
        check=self.ask('出基洛夫啊，还有辐射兵能出吗')['生产核对']
        self.assertEqual(set(check['本帧品种']),{'ZEP','DESO'})
        self.assertIn('NATECHC',check['我方已建兵营车厂和科技'])
        z=check['本帧品种']['ZEP']
        self.assertEqual((z['当前'],z['产线'],z['单价'],z['我方在场']),('可造','车辆',2400,0))
        self.assertIn('尚未开工',z['实时进度'])
        self.s['_priority_product']='ZEP'
        self.assertIn('不等它造完',self.ask('出基洛夫啊')['生产核对']['本帧品种']['ZEP']['实时进度'])
        self.s['factories']['Vehicle'].update(ready=True,progress=100)
        self.assertNotIn('撤掉',self.ask('出基洛夫啊')['生产核对']['本帧品种']['ZEP']['实时进度'])
        self.s['factories']['Vehicle'].update(type='ZEP',queued=5,ready=False,progress=17)
        self.assertEqual(self.ask('造好了没')['生产核对']['本帧品种']['ZEP']['实时进度'],'队首在产')

    def test_missing_offer_does_not_invent_a_missing_lab_or_use_enemy_unlocks(self):
        self.s['buildable']=[dict(type='DESOR',lane='Infantry',cost=1000)]
        rows=self.ask('基洛夫和辐射兵能造吗')['生产核对']['本帧品种']
        self.assertIn('原因未确认',rows['ZEP']['当前'])
        self.assertNotIn('DESO',rows)
        self.assertEqual(rows['DESOR']['当前'],'可造')
        self.assertNotIn('生产核对',self.ask('你有多少钱'))

    def test_missing_projection_never_claims_raw_cells_are_map_positions(self):
        del self.p['地图索引']
        data = self.ask('你在哪？',[(46504,'受理','推进 → 144,129')])
        self.assertNotIn('144,129',str(data))
        self.assertNotIn('建造厂位置',data)
        self.assertNotIn('地图坐标',data)


if __name__ == '__main__':
    unittest.main()
