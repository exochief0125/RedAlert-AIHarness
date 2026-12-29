"""Only explicit, unambiguous player orders may produce units."""
from copy import deepcopy
import unittest

from chat_intel import snapshot
from player_intent import explicit_focus, mentions, parse


def offer(code, cost=1000):
    return dict(type=code, cost=cost, lane='Vehicle' if code=='ZEP' else 'Infantry')


class SpyContextTests(unittest.TestCase):
    def setUp(self):
        self.s = dict(frame=21664, money=5300, power=[500,200],
                      standing_orders='停止主动进攻，等待玩家明确解除', order_focus='间谍',
                      _priority_product='ZEP', objects=[], factories={},
                      buildable=[offer('SBTR'),offer('ZEP',2400),offer('DESO',950),offer('E2',60)])

    def ask(self,text):
        before=deepcopy(self.s)
        result=snapshot(self.s,{'混编与出击':{'主力':'很长的战况'*800}},'',{},(),text)
        self.assertEqual(self.s,before)
        self.assertEqual(result['当前玩家指令'],self.s['standing_orders'])
        return result

    def rows(self,text):
        return self.ask(text)['生产核对']['本帧品种']

    def test_last_match_switches_topic_and_does_not_resume_old_order(self):
        self.s['factories']['Vehicle']=dict(type='HTNK',queued=2,progress=52)
        for text,focus,code in [('造点基洛夫','基洛夫','ZEP'),('派点间谍去他家','间谍','SBTR'),
                                ('你造不造？','间谍','SBTR'),('我说间谍你造不造？','间谍','SBTR'),
                                ('基洛夫炸对面基地','基洛夫','ZEP')]:
            with self.subTest(text=text):
                self.s['order_focus']=explicit_focus(text,self.s) or self.s['order_focus']
                result=self.ask(text)
                self.assertEqual(result['对话焦点'],focus)
                rows=result['生产核对']['本帧品种']
                self.assertEqual(set(rows),{code})
                if code=='SBTR':
                    self.assertEqual((rows[code]['名称'],rows[code]['当前'],rows[code]['单价']),
                                     ('破坏者','可造',1000))
                if text!='造点基洛夫':
                    self.assertIsNone(parse(text,self.s))
                    self.assertNotIn('撤掉',str(rows))
        self.assertEqual(set(self.rows('造点基洛夫\n派点间谍去他家\n你造不造？')),{'SBTR'})

    def test_generic_alias_uses_live_variant_and_named_orders_use_exact_type(self):
        for code,label in [('SPY','间谍'),('SBTR','破坏者'),('INTRUDER','渗透者'),('CLAIR','千里眼机器人')]:
            with self.subTest(code=code):
                self.s['buildable']=[offer(code),offer('ZEP')]
                for text in ('间谍','特工','渗透兵',label,code.lower()):
                    self.assertEqual(set(self.rows('能不能出'+text+'？')),{code})
                    self.assertEqual(parse('出两个'+text,self.s).product,code)
                self.assertEqual(set(self.rows('你造不造？')),{code})
                self.assertIsNone(parse('造间谍卫星',self.s))
                self.assertIsNone(parse('别造间谍',self.s))
                self.assertNotIn('生产核对',self.ask('防间谍'))

    def test_missing_palette_owned_and_enemy_evidence_are_distinct(self):
        self.s['buildable']=[offer('ZEP')]
        self.s['objects']=[dict(type='SPY',kind=0,side=2,hp=75)]
        check=self.ask('你造不造？')['生产核对']
        self.assertEqual(check['本帧品种'],{})
        self.assertIn('原因未确认',check['间谍类'])
        self.assertNotIn('实验室',str(check))
        self.s['objects'].append(dict(type='SBTR',kind=0,side=0,hp=45))
        rows=self.rows('派间谍')
        self.assertEqual(set(rows),{'SBTR'})
        self.assertEqual(rows['SBTR']['我方在场'],1)
        self.assertIn('原因未确认',rows['SBTR']['当前'])
        del self.s['buildable']
        self.assertIn('未取得',self.rows('能造吗？')['SBTR']['当前'])

    def test_second_faction_palette_does_not_authorize_arbitrary_order(self):
        self.s['buildable'].append(offer('SPY'))
        self.assertEqual(set(self.rows('能造间谍吗？')),{'SBTR','SPY'})
        self.assertIsNone(parse('造间谍',self.s))
        self.assertFalse(mentions('帮我造间谍','SBTR',{'SPY','SBTR'}))
        self.assertEqual(parse('造两个破坏者',self.s).product,'SBTR')

    def test_other_products_and_unrelated_questions(self):
        for text,code in [('辐射兵','DESO'),('E2','E2'),('动员兵','E2'),('基洛夫','ZEP')]:
            self.assertEqual(set(self.rows('能造'+text+'吗？')),{code})
            self.s['order_focus']=text
            self.assertEqual(set(self.rows('进度呢？')),{code})
        self.s['order_focus']='间谍'
        self.assertNotIn('生产核对',self.ask('你有多少钱'))
        self.assertEqual(self.ask('')['对话焦点'],'间谍')
        self.s['buildable'].append(offer('DOG'))
        self.assertEqual(set(self.rows('造两条军犬防间谍')),{'DOG'})
        self.assertEqual(set(self.rows('SBTR ZEP 都能造吗？')),{'SBTR','ZEP'})
        self.assertIn('原因未确认',self.rows('能造犀牛重型坦克吗？')['HTNK']['当前'])
        self.assertIsNone(parse('造犀牛重型坦克',self.s))

    def test_queue_tail_is_not_delivered_and_not_reported_as_canceled(self):
        self.s['factories']['Infantry']=dict(type='E2',queued=3,progress=21)
        self.s['commitments']=[dict(head='E2',tail=[['SBTR',1000],['SBTR',1000]])]
        self.s['_priority_product']='SBTR'
        row=self.rows('进度呢？')['SBTR']
        self.assertEqual(row['队首之后数量'],2)
        self.assertEqual(row['我方在场'],0)
        self.assertIn('已排',row['实时进度'])
        self.assertNotIn('撤掉',row['实时进度'])


if __name__=='__main__':
    unittest.main()
