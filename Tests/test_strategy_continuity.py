"""Follow a real FieldCommand snapshot through independent strategy reviews."""
import json
import unittest

from battle_strategy import notes, review_choices
from strategy_lane import StrategyLane, brief
from test_battle_strategy import scenario, GRID


class StrategyContinuity(unittest.TestCase):
    def setUp(self):
        self.s,self.field,self.player=scenario()
        self.initial=self.options()

    def options(self):
        return notes(self.s,self.field,self.player.book,GRID)

    def fact(self,options,prior=None,**packet):
        messages=brief(dict(帧=self.s['frame'],混编与出击=self.s['forces'],
                            _battle_options=options,**packet),'',prior)
        self.assertEqual(len(messages),2)
        self.assertIn('真人队友当前任务优先',messages[0]['content'])
        self.assertIn('生产区',messages[0]['content'])
        self.assertNotIn('_controlled',messages[1]['content'])
        self.assertNotIn('center',messages[1]['content'])
        return json.loads(messages[1]['content'])

    def test_old_numbers_never_select_the_new_occupant(self):
        prior=dict(建议='【主攻T1】旧判断已清场',决策=review_choices('【主攻T1】',self.initial))
        options=self.options()
        fronts=options['目标']
        fronts['T1'],fronts['T2']=fronts['T2'],fronts['T1']
        facts=self.fact(options,prior)
        self.assertEqual(facts['原主攻现编号'],'T2')
        self.assertNotIn('旧判断已清场',str(facts))
        fronts['T2']['area']['owner']=7
        self.assertNotIn('原主攻现编号',self.fact(options,prior))

    def test_marching_wave_not_redirected_by_new_opinion(self):
        w=self.field.wave
        self.s['_doctrine']=review_choices('【主攻T1 稳推】',self.initial)
        w.advance(self.s,self.player.book)
        self.assertTrue(w.members)
        original=w.target['id']
        other=next(k for k,v in self.initial['目标'].items() if v['id']!=original)
        report=dict(版本=2,决策=review_choices(f'【主攻{other} 换线】',self.initial))
        self.s['frame']+=8
        self.field.observe(self.s,self.player,report)
        w.advance(self.s,self.player.book)
        self.assertNotEqual(w.phase,'回撤')
        self.assertEqual(w.target['id'],original)
        options=self.options()
        facts=self.fact(options,report)
        active=facts['战场实力']['本波实攻']
        self.assertEqual(options['目标'][active]['id'],original)
        self.assertNotEqual(active,facts['原主攻现编号'])
        w.phase='回撤'
        self.assertNotIn('本波实攻',self.options()['战场实力'])

    def test_contact_lost_then_confirmed_destroyed(self):
        self.assertEqual(set(self.initial['战场实力']['敌生产区']),{'T1','T2'})
        self.s['objects']=[u for u in self.s['objects'] if u['id']!=6]
        self.s['frame']+=8
        self.player.publish(self.s)
        options=self.options()
        intel=options['战场实力']
        code=next(k for k,v in options['目标'].items() if v['id']==6)
        self.assertIn(code,intel['生产区待核实'])
        self.assertNotIn(code,intel['敌生产区'])
        self.s.update(frame=self.s['frame']+8,events=[dict(kind='killed',unit=6)])
        self.player.publish(self.s)
        self.assertNotIn('生产区待核实',self.options()['战场实力'])

    def test_player_stop_and_assault_do_not_leak_autonomous_fronts(self):
        for message in ('遵令暂停主动进攻','由玩家总攻接管'):
            self.s['forces']['主力']=message
            options=self.options()
            options['高地机会']={'相邻据点':'T1'}
            command=review_choices('【主攻T2 备用T1 高地 歼敌 不扩】',options)
            self.assertEqual(command,{'capacity':'hold'})
            facts=self.fact(options,dict(决策=review_choices('【T1】',self.initial)),
                            玩家优先任务=message)
            self.assertEqual(facts['玩家优先任务'],message)
            self.assertNotIn('原主攻现编号',facts)

    def test_stall_calls_for_evidence_without_forcing_a_change(self):
        lane=StrategyLane(dict(model='local',strategy_mode='advisory'),0)
        packet={'帧':200,'资金':100,'混编与出击':{'上波受阻帧':150}}
        lane.observe(self.s,packet,{},1)
        self.assertIn('复核行军通路',lane.intel.reason)
        self.assertNotIn('重选',lane.intel.reason)
        self.assertIsNone(lane.stop)

    def test_missing_primary_cannot_promote_a_backup_by_accident(self):
        for tag in ('无主攻','主攻T99'):
            selected=review_choices(f'【{tag} 备用T2 不扩】',self.initial)
            self.assertEqual(selected,{'capacity':'hold'})
        self.assertIn('next_area',review_choices('【主攻T1 备用T2】',self.initial))


if __name__=='__main__':
    unittest.main()
