"""Replay observed chat envelope shapes. No model, game, or persistent database."""
import json
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import dialog_lane
from chat_compact import clean_history, payload, preview_reply


class ChatEnvelopes(unittest.TestCase):
    def test_public_text_and_private_memo_from_two_record_stream(self):
        for order in ('跟我走', '过桥', '往东走'):
            raw = '{"t":"reply","c":"好，%s。"}\n{"t":"memo","c":"玩家要求%s。"}' % (order, order)
            self.assertEqual(dialog_lane.parse_reply(raw, order), ('好，'+order+'。','玩家要求'+order+'。'))
            self.assertEqual(clean_history(raw), '好，'+order+'。')
            for end in range(1,len(raw)+1):
                self.assertEqual(preview_reply(raw[:end].split('\n')[0]), '')

    def test_private_analysis_never_enters_reply_history_or_preview(self):
        for raw in (
                '{"thinking":"私有\\n交接：进攻","回复":"收到。"}',
                '```json\n{"necessary_reply":"收到。","reasoning":"私有"}\n```',
                '[{"type":"thinking","text":"私有"},{"type":"reply","content":"收到。"}]',
                '<think>私有\n交接：进攻</think>收到。\n交接：无'):
            self.assertEqual(dialog_lane.parse_reply(raw,'听见没？'), ('收到。',''))
            for end in range(1,len(raw)+1):
                self.assertEqual(preview_reply(raw[:end].split('\n')[0]), '')
        self.assertEqual(preview_reply('我来'), '我来')
        self.assertEqual(dialog_lane.parse_reply('[50,50] 待命。\n交接：无','你在哪？'),('[50,50] 待命。',''))

    def test_no_standalone_private_or_tactical_payload(self):
        for raw in ('{"thinking":"私有"}', '{"thinking":"私有', '<think>私有', '交接：原地不动',
                    '{"t":"memo","c":"进攻"}','{"actions":[{"op":"attack"}]}\n交接：派兵',
                    '{"op":"queue","text":"生产5架"}','{"role":"analysis","text":"私有"}',
                    '{"reply":"收到。","actions":[{"op":"attack"}],"memo":"进攻"}',
                    '{"reply":"{\\"op\\":\\"attack\\"}"}'):
            with self.assertRaises(ValueError):
                dialog_lane.parse_reply(raw,'收到没？')
            self.assertFalse(clean_history(raw))

    def test_original_order_wins_over_wrong_semantic_handoff(self):
        for question,brief in (
                ('派点间谍去他家','工程行动|建造厂|步行|返家|左上'),
                ('基洛夫炸对面基地','优先生产基洛夫飞艇×5'),
                ('派基洛夫炸对面的建造厂','优先生产基洛夫飞艇×5')):
            reply,memo=dialog_lane.parse_reply('收到。\n交接：'+brief,question)
            self.assertEqual(reply,'收到。')
            self.assertNotIn(brief,memo)
            self.assertIn(question,memo)
        for question in ('你造不造？','我说间谍你造不造？','刚才怎么分工的？','你在哪？'):
            self.assertEqual(dialog_lane.parse_reply('核对中。\n交接：优先生产飞艇',question)[1],'')
        self.assertEqual(dialog_lane.parse_reply('收到。\n交接：优先生产基洛夫', '出基洛夫')[1],'优先生产基洛夫')
        order='工程行动|建造厂|防空车|返家|就近'
        self.assertEqual(dialog_lane.parse_reply('收到。\n交接：'+order,'防空车送工程师偷基地，然后车回家')[1],order)

    def test_only_ai_rows_are_normalized_before_compaction(self):
        raw='{"thinking":"内部推理","回复":"收到。"}'
        rows=[(1,'玩家','{"t":"memo"}'),(2,'AI',raw),(3,'AI','{"actions":[]}')]
        self.assertEqual(payload(0,'',rows)['消息'], [[1,'玩家','{"t":"memo"}'],[2,'AI','收到。']])
        self.assertEqual(rows[1][2], raw)

    def test_worker_hides_internal_chunks_and_keeps_assignment(self):
        def dialog(cfg,metrics,upto):
            metrics['chat_pending']=[1]
            return {'消息':[[1,'玩家','往东走']]},1,None
        async def transfer(cfg,text,role,*args):
            self.assertEqual(json.loads(text)['请回复'][0][2], '往东走')
            raw='{"t":"reply","c":"好的。"}\n{"t":"memo","c":"玩家要求往东走"}'
            for ch in raw:
                cfg['_chat_delta'](ch)
            return raw
        job=dict(kind='聊天',frame=32,upto=1,s={},packet={},plan='',report={},activity=[])
        results=queue.Queue()
        with patch.object(dialog_lane,'transfer',transfer), patch.object(dialog_lane,'snapshot',return_value={}):
            dialog_lane.worker(SimpleNamespace(dialog=dialog),{},job,results,threading.Event(),lambda cfg:'idle')
        typ,result=results.get_nowait()
        self.assertEqual((typ,result['state']),('end','ok'))
        self.assertEqual((result['reply'],result['brief']),('好的。','玩家要求往东走'))


if __name__=='__main__':
    unittest.main()
