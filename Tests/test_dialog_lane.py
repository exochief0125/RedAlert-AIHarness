"""Isolated chat lane. Exercise the real worker, SQLite and streaming UI without a server."""
import json
from pathlib import Path
import sqlite3
from uuid import uuid4
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import dialog_lane
from chat_store import Store
from teammate_panel import Panel
from teammate_window import chat_status


class Inline:
    """Control the observer's exact polling points, without clocks or sleeps."""
    def __init__(self, *, target, args, **_):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class DialogTests(unittest.TestCase):
    def setUp(self):
        # Windows' private temp ACL may exclude the portable test runner.
        self.wd = Path(__file__).resolve().parent / ('.dialog-test-' + uuid4().hex)
        self.wd.mkdir()
        self.addCleanup(self.wd.rmdir)
        for name in ('chat.sqlite3','chat.sqlite3-wal','chat.sqlite3-shm','dialog_lane.jsonl',
                     'orders.json','actions.jsonl'):
            self.addCleanup((self.wd/name).unlink, missing_ok=True)
        self.sid = 'seat.1'
        self.panel = Panel(self.wd, self.sid)
        self.addCleanup(self.panel.close)
        self.db = Store(self.wd)  # separate UI connection
        self.addCleanup(self.db.close)
        self.gate = Mock(return_value='idle')
        self.lane = dialog_lane.DialogLane(self.panel, dict(chat=20000, model='mock'), self.gate)
        self.addCleanup(self.lane.close)
        self.state = dict(frame=42, objects=[], factories={}, money=1000, power=[90, 60])
        self.now = 10.
        self.prompts, self.visible = [], []
        self.chunks = ['收到。', '\n交接：无']
        self.during = None
        for stub in (
            patch.object(dialog_lane, 'threading', SimpleNamespace(Event=threading.Event, Thread=Inline)),
            patch.object(dialog_lane, 'transfer', self.transfer),
            patch('chat_compact.requests.Session', side_effect=AssertionError('no HTTP')),
            patch.object(self.lane.conversation.counter.__class__, '__call__', lambda _,cfg,text: len(text)),
            patch('agent.send', side_effect=AssertionError('no orders')),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    async def transfer(self, cfg, text, role, limit, metrics, stop, seconds):
        self.prompts.append(json.loads(text))
        if self.during:
            self.during()
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            cfg['_chat_delta'](chunk)
            self.lane.poll(self.now, 42)
            self.visible.append(chat_status(self.panel.view['dialog'], set())[1])
        return ''.join(self.chunks)

    def post(self, text):
        return self.db.post(self.sid, text, 42)

    def turn(self, elapsed=.25, **opts):
        self.now += elapsed
        self.lane.poll(self.now, 42)
        control = dict(busy=False, combat=False, due=self.now+1)
        self.lane.offer(self.now, self.state, dict, '守桥', {}, **{**control, **opts})
        self.lane.poll(self.now, 42)

    def test_stream_hides_private_note_and_only_final_reply_enters_history(self):
        mid = self.post('西桥你守？')
        self.chunks = ['我来', '守西桥。\n交', '接：电脑守西桥']
        self.turn()
        self.assertIn('我来', self.visible)
        self.assertNotIn('交接', ''.join(self.visible))
        self.assertNotIn('电脑守西桥', ''.join(self.visible))
        self.assertEqual(self.lane.view['partial'], '')
        rows = self.db.rows(self.sid)
        self.assertEqual([r[2] for r in rows], ['西桥你守？', '我来守西桥。'])
        self.assertEqual((rows[0][3],rows[1][5]), (42,mid))

        self.assertEqual(self.db.agreements(self.sid), [(mid,42,'电脑守西桥')])
        self.assertEqual(chat_status(dict(status='正在回复',parent=mid,partial='我来'),{mid}), ('',''))
        log = (self.wd/'dialog_lane.jsonl').read_text(encoding='utf8')
        for private in ('电脑守西桥','我来守西桥','西桥你守'):
            self.assertNotIn(private, log)

    def test_real_model_label_variants_and_missing_handoff(self):
        reply,note=dialog_lane.parse_reply('**第一行**：我守右边。\n\n**第二行**：交接：电脑守右边','守右边')
        self.assertEqual((reply,note),('我守右边。','电脑守右边'))
        reply,note=dialog_lane.parse_reply('我马上调一队过去。\n交接：无','先把一队兵调到[50,50]')
        self.assertIn('[50,50]',note)
        self.assertFalse(dialog_lane.parse_reply('我守左边。\n交接：无','刚才怎么分工的？')[1])

    def test_critical_notice_is_independent_and_optional(self):
        for message in ('静默','西桥遭到进攻，帮忙撤出工程师。'):
            async def alert(cfg,text,*args):
                self.assertEqual(cfg['_kind'],'战略提醒')
                return message
            self.lane.fair=False
            self.lane.notice=4
            self.now+=1
            with patch.object(dialog_lane,'transfer',alert):
                self.lane.offer(self.now,self.state,dict,'',{'版本':4},busy=False,combat=False,due=0)
                self.lane.poll(self.now,42)
        self.assertEqual([r[2] for r in self.db.rows(self.sid)],['西桥遭到进攻，帮忙撤出工程师。'])
        self.assertFalse(self.db.agreements(self.sid))

    def test_same_frame_late_player_input_is_not_consumed_or_deduplicated(self):
        a = self.post('先守桥')
        b = self.post('守五分钟')
        self.during = lambda: self.post('改为两分钟')
        self.turn()
        c = self.db.unread(self.sid)
        self.assertGreater(c, b)
        self.assertEqual(self.prompts[0]['本批玩家新消息序号'], [a,b])
        self.assertNotIn('改为两分钟', str(self.prompts[0]))
        self.during = None
        self.turn()
        self.assertEqual(len(self.prompts),1)  # allow a tactical turn first
        self.turn(paused=True)
        self.assertEqual(self.prompts[1]['本批玩家新消息序号'], [c])
        rows = self.db.rows(self.sid)
        self.assertEqual([r[5] for r in rows if r[1]=='AI'], [b,c])
        self.assertFalse(self.db.unread(self.sid))
        self.assertFalse(self.db.deliver(self.sid,[c],42,'重复','重复'))
        self.assertEqual(self.db.rows(self.sid), rows)

    def test_superseded_session_cannot_deliver(self):
        mid = self.post('守桥')
        self.during = lambda: self.db.bind('seat.2')
        self.chunks = ['好。\n交接：守桥']
        self.turn()
        self.assertEqual(self.db.unread(self.sid), mid)
        self.assertEqual(self.db.rows('seat.2'), [])
        self.assertEqual(self.db.agreements(self.sid), [])
        self.assertEqual(len(self.db.rows(self.sid)), 1)

    def test_partial_error_retries_once_after_backoff(self):
        mid = self.post('你在哪？')
        self.chunks = ['半句', TimeoutError()]
        self.turn()
        self.assertEqual(self.lane.view['status'], '稍后重试')
        self.assertEqual(self.lane.view['partial'], '')
        self.assertEqual(self.db.unread(self.sid), mid)
        self.turn()
        self.assertEqual(len(self.prompts), 1)
        self.chunks = ['在桥头。\n交接：无']
        self.turn(2)
        self.assertEqual([r[2] for r in self.db.rows(self.sid)], ['你在哪？','在桥头。'])
        self.assertFalse(self.db.agreements(self.sid))

    def test_empty_or_private_only_reply_neither_leaks_nor_marks_read(self):
        mid = self.post('听见吗？')
        for chunks in ([], ['  '], ['交','接：私有备忘']):
            with self.subTest(chunks=chunks):
                self.chunks = chunks
                self.turn(2)
                self.assertEqual(self.db.unread(self.sid), mid)
                self.assertEqual(len(self.db.rows(self.sid)), 1)
                self.assertFalse(self.db.agreements(self.sid))
                self.assertNotIn('私有备忘', ''.join(self.visible))

    def test_sqlite_contention_retries_delivery_without_regeneration(self):
        mid = self.post('去北边')
        self.chunks = ['好。\n交接：去北边']
        with patch.object(self.panel.db,'deliver',side_effect=sqlite3.OperationalError('busy')):
            self.turn()
            self.assertIsNone(self.lane.stop)
            self.assertIsNotNone(self.lane.need_delivery)
        self.assertEqual(self.db.unread(self.sid), mid)
        self.assertFalse(self.db.agreements(self.sid))
        self.turn()
        self.assertEqual(len(self.prompts), 1)
        self.assertFalse(self.db.unread(self.sid))
        self.assertEqual(self.db.agreements(self.sid), [(mid,42,'去北边')])

    def test_tactical_cursor_independent_of_chat_seen_and_ordered(self):
        ids = []
        for i in range(10):
            mid = self.post(f'要求{i}')
            ids.append(mid)
            self.assertTrue(self.db.deliver(self.sid,[mid],42,'好',f'备忘{i}'))
        self.assertFalse(self.db.unread(self.sid))
        first = self.db.agreements(self.sid)
        self.assertEqual([r[0] for r in first], ids[:8])
        self.assertEqual(self.db.agreements(self.sid), first)
        self.db.applied(self.sid,ids[:8],50)
        self.db.applied(self.sid,ids[:8],51)
        self.assertEqual([r[0] for r in self.db.agreements(self.sid)], ids[8:])
        self.assertFalse(self.db.agreements('seat.2'))
        self.db.applied(self.sid,ids[8:],60)
        self.assertFalse(self.db.agreements(self.sid))

    def test_busy_gate_and_tactical_priority_do_not_lose_messages(self):
        self.post('守哪里？')
        self.turn(busy=True)
        self.turn(combat=True,due=0)
        self.gate.assert_not_called()
        self.gate.return_value='busy'
        self.turn()
        self.assertFalse(self.prompts)
        self.assertTrue(self.db.unread(self.sid))
        self.gate.return_value='idle'
        self.turn(4,combat=True,due=0)
        self.assertEqual(len(self.prompts),1)
        self.assertFalse(self.db.unread(self.sid))

    def test_chat_cannot_issue_orders_and_activity_is_not_public_chat(self):
        self.panel.status('正在决策')
        self.db.publish(self.sid,self.panel.view,[(42,'受理','行动记录专用')])
        self.turn()
        self.assertFalse(self.prompts)
        self.assertFalse(self.db.rows(self.sid))
        self.post('你在哪里？')
        self.chunks = ['{"actions":[{"op":"queue","product":"E1"}]}\n交接：无']
        self.turn()
        self.assertEqual(self.panel.view['status'],'正在决策')
        self.assertNotIn('行动记录专用',str(self.db.rows(self.sid)))
        self.assertFalse(self.db.agreements(self.sid))
        self.assertFalse((self.wd/'orders.json').exists())
        self.assertFalse((self.wd/'actions.jsonl').exists())


if __name__=='__main__':
    unittest.main()
