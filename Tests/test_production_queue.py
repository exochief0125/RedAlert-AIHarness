"""Exercise the offline seat without launching VERA or a model."""
import json
import unittest
from unittest.mock import patch

from bot_prompt import compact
from bot_rules import factory_snapshot
from mission_memory import MissionMemory
from player_tools import situation
from production import BotPlayer
from teammate_panel import queue_rows


def order(t,n=5):
    return dict(op='queue',product=t,count=n)


def seat():
    return dict(session='test',seat='ally',house=1,frame=17816,
                bot=dict(active=True,slot=2,domains=15,human_house=0),
                money=100000,power=[200,20],objects=[],factories={},commitments=[],
                buildable=[dict(type=t,lane='Infantry',kind=0,cost=600)
                           for t in ('DUNE','YURI','HARP')]+[
                           dict(type='YTNK',lane='Vehicle',kind=1,cost=600)])


def infantry(s,head,tail,ready=False):
    s['frame']+=8
    s['factories']['Infantry']=dict(type=head,queued=1+len(tail),ready=int(ready),
                                    progress=100 if ready else 40)
    s['commitments']=[dict(head=head,balance=0,tail=[[t,600] for t in tail])]


class ProductionQueueTests(unittest.TestCase):
    def test_ten_dune_then_yuri_does_not_drop_second_batch(self):
        s=seat()
        bot=BotPlayer()
        first,errors,_=bot.compile(s,s,[order('DUNE',10)])
        self.assertFalse(errors)
        self.assertEqual([o['product'] for o in first],['DUNE']*5)
        bot.submitted()
        bot.acknowledge(first,dict(statuses=['Ok']*5))
        infantry(s,'DUNE',['DUNE']*4,True)
        sent,errors,_=bot.compile(s,s,[order('YURI')])
        self.assertEqual((sent,errors),([],[]))
        self.assertEqual(bot.outstanding(),{'步兵':[['DUNE',5],['YURI',5]]})
        self.assertFalse(bot.advance(s))
        infantry(s,'DUNE',[],True)
        self.assertFalse(bot.advance(s))
        s['factories'].clear()
        s['commitments'].clear()
        for t in ('DUNE','YURI'):
            s['frame']+=8
            sent=bot.advance(s)
            self.assertEqual([a['product'] for a in sent],[t]*5)
            bot.submitted()
            bot.acknowledge(sent,dict(statuses=['Ok']*5))
        self.assertFalse(bot.outstanding())
        self.assertFalse(bot.advance(s))

    def test_other_lane_sends_without_overwriting_pending(self):
        s=seat()
        bot=BotPlayer()
        bot.compile(s,s,[order('DUNE',10)])
        bot.submitted()
        infantry(s,'DUNE',['DUNE']*3)
        sent,errors,_=bot.compile(s,s,[order('YURI'),order('YTNK')])
        self.assertFalse(errors)
        self.assertEqual([a['product'] for a in sent],['YTNK']*5)
        self.assertEqual(bot.outstanding(),{'步兵':['DUNE',5]})
        bot.submitted()
        self.assertEqual(bot.outstanding(),{'步兵':[['DUNE',5],['YURI',5]]})

    def test_mixed_line_ready_is_one_and_tail_has_its_own_types(self):
        s=seat()
        infantry(s,'DUNE',['DUNE']*4+['YURI']*5,True)
        with patch('teammate_panel.title',side_effect=lambda t:t):
            rows=queue_rows(s,{'步兵':['HARP',5]})
        self.assertIn('DUNE ×1 待出厂',rows[0])
        self.assertIn('另排9',rows[0])
        self.assertIn('DUNE×4、YURI×5',rows[1])
        self.assertIn('HARP×5',rows[2])
        packet=json.loads(situation(dict(briefing='test'),s,MissionMemory(),{},[],[]))
        line=json.loads(compact(packet))['当前生产队列']['Infantry']
        self.assertEqual(line['排队明细'],[['DUNE',4],['YURI',5]])
        self.assertEqual(line['queued'],10)
        self.assertNotIn('排队明细',s['factories']['Infantry'])

    def test_observed_tail_prevents_duplicates_behind_another_type(self):
        s=seat()
        infantry(s,'HARP',['DUNE']*5)
        sent,errors,_=BotPlayer().compile(s,s,[order('DUNE'),order('YURI')])
        self.assertEqual([a['product'] for a in sent],['YURI']*5)
        self.assertEqual([i for i,_ in errors],[0])

    def test_missing_or_ambiguous_ledger_does_not_invent_types(self):
        s=seat()
        infantry(s,'DUNE',['YURI']*5)
        s['commitments']*=2
        self.assertNotIn('排队明细',factory_snapshot(s)['Infantry'])
        del s['commitments']
        s['factories']['Building']=dict(type='YAPOWR',queued=1,ready=1)
        rows=queue_rows(s,{})
        self.assertIn('另排5',rows[0])
        self.assertNotIn('×6',rows[0])
        self.assertIn('待放置',rows[1])


if __name__=='__main__':
    unittest.main()
