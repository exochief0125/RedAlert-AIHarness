"""Public player chat -> command ledger -> VERA mailbox, including slow tactical replies."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import queue
import threading
import dialog_lane
import unittest

from chat_store import Store
from player_priority import Priority
from production import BotPlayer
from standing_orders import directive
from test_assault import GRID, HOME, GOAL, ids, unit
import test_priority_driver as driver


class Commands(unittest.TestCase):
    def setUp(self):
        self.p=Priority(GRID)
        self.p.mass=True
        self.player=BotPlayer()
        self.s=dict(frame=1160,session='s',seat='ally',house=1,
             bot=dict(active=True,slot=2,domains=15,human_house=0),
             objects=[unit(1,'NACNST',3),unit(2,'HARV',1),unit(3,'SMCV',1),
                      unit(4,'E2',side=1),unit(5,'GACNST',3,GOAL,side=2)]
                      +[unit(i,'E2') for i in range(10,210)],
             survey={},money=5000,power=[300,100],factories={},commitments=[],
             buildable=[dict(type='SBTR',lane='Infantry',kind=0,cost=1000),
                        dict(type='ZEP',lane='Vehicle',kind=1,cost=2000)])
        self.p.publish(self.s)

    def test_hold_sticks_across_acks_compaction_replay_and_invented_handoffs(self):
        with TemporaryDirectory() as td,closing(Store(Path(td))) as db:
            db.bind('s')
            panel=SimpleNamespace(sid='s',db=db)
            for text in ['别急着上，等我命令','我坦克上，你先不动']+['你还记得吗？']*12:
                db.post('s',text,1160)
                pending=db.pending_ids('s',db.latest('s'))
                self.assertTrue(db.deliver('s',pending,1200,'好，我现在进攻','工程行动|建造厂|步行|返家|左上'))
                self.p.poll(panel,self.s)
                self.assertTrue(self.p.standing.hold)
                self.assertIsNone(self.p.operation)
            a=self.p.advance(self.s,self.player)
            self.assertEqual([len(x['units']) for x in a],[64,64,64,8])
            self.assertEqual(set(ids(a)),set(range(10,210)))
            self.p.standing.receipt(a,dict(statuses=['Ok','Refused','Ok','Ok']),1200)
            self.s['frame']+=8
            b=self.p.advance(self.s,self.player)
            self.assertEqual(b,[a[1]])
            self.p.standing.receipt(b,dict(statuses=['Ok']),1208)
            self.assertEqual(self.p.advance(self.s,self.player),[])
            self.assertTrue(self.p.standing.hold)
            db.compact('s',0,db.latest('s'),'进攻',2)
            again=Priority(GRID)
            again.poll(panel,self.s)
            self.assertTrue(again.standing.hold)
            db.post('s','现在可以攻击了吗？',1280)
            again.poll(panel,self.s)
            self.assertTrue(again.standing.hold)
            db.post('s','现在可以进攻了',1300)
            again.poll(panel,self.s)
            self.assertFalse(again.standing.hold)
            db.bind('new')
            other=Priority(GRID)
            other.poll(SimpleNamespace(sid='new',db=db),self.s)
            self.assertFalse(other.standing.context())

    def test_last_gate_never_trusts_fields_copied_from_direct_order(self):
        self.p.receive(1,'停止进攻，继续造基洛夫',self.s)
        self.assertEqual(self.p.req.product,'ZEP')
        a=self.p.advance(self.s,self.player)
        noise=[dict(op=op,units=[10],trusted=True) for op in
               ('attack','attack_move','move','capture','guard','superweapon','force_attack','plan_commit','plant_c4','enter')]
        queue=dict(op='queue',units=[],product='ZEP')
        got,scouts=self.p.standing.final(noise+[dict(a[0]),queue]+a,[0,1,2])
        self.assertEqual(got,[queue]+a)
        self.assertFalse(scouts)

    def test_spy_order_not_engineer_or_previous_product(self):
        self.p.receive(1,'造点基洛夫',self.s)
        self.p.receive(3,'派点间谍去他家',self.s)
        for i,q in [(5,'你造不造？'),(7,'我说间谍你造不造？')]:
            self.p.receive(i,q,self.s)
            self.p.publish(self.s)
            self.assertEqual(self.s['order_focus'],'间谍')
            self.assertEqual(self.p.req.product,'SBTR')
            self.assertIsNone(self.p.operation)
        self.assertIn('SBTR',[a.get('product') for a in self.p.advance(self.s,self.player)])
        self.s['objects'].append(unit(501,'SBTR'))
        self.s['objects'][4]['type']='GAPOWR'
        self.s['frame']+=96
        self.assertEqual(self.p.advance(self.s,self.player),[dict(op='capture',units=[501],target=5)])
        self.p.receive(9,'别再进攻',self.s)
        self.assertFalse(self.p.standing.spy)

    def test_player_specific_bomber_order_does_not_release_ground_units(self):
        self.s['objects'].append(unit(502,'ZEP',1))
        self.p.receive(1,'只守不攻',self.s)
        a=self.p.advance(self.s,self.player)
        self.p.standing.receipt(a,dict(statuses=['Ok']*len(a)),1160)
        self.p.receive(2,'基洛夫炸对面基地',self.s)
        a=self.p.advance(self.s,self.player)
        self.assertEqual(ids(a),[502])
        self.assertTrue(self.p.standing.hold)
        self.assertEqual(self.p.standing.final(a+[dict(op='attack_move',units=[10],cell=GOAL)],[])[0],a)

    def test_spy_progress_uses_real_production_lane_without_an_invented_reply(self):
        self.p.receive(3,'派点间谍去他家',self.s)
        self.s.update(factories={'Infantry':dict(type='DESO',progress=60,ready=0,queued=1)})
        self.p.publish(self.s)
        class Mail:
            def dialog(_,cfg,m,upto):
                m['chat_pending']=[5]
                return {'消息':[[5,'玩家','你造不造？']]},5,None
        q=queue.Queue()
        job=dict(kind='聊天',s=self.s,packet={},plan='',report={},activity=[],frame=1170,upto=5)
        with patch.object(dialog_lane,'transfer',side_effect=AssertionError('no extra inference')):
            dialog_lane.worker(Mail(),{},job,q,threading.Event(),lambda _: 'idle')
        answer=q.get_nowait()[1]
        self.assertIn('破坏者',answer['reply'])
        self.assertIn('尚未开工',answer['reply'])
        self.assertNotIn('排在后面',answer['reply'])
        self.assertEqual(answer['brief'],'')

    def test_coop_recall_retries_missing_engine_confirmation(self):
        self.p.mass=False
        self.p.receive(1,'全军进攻',self.s)
        self.p.advance(self.s,self.player)
        self.p.receive(2,'全军撤退',self.s)
        self.s['frame']+=8
        orders=self.p.advance(self.s,self.player)
        self.assertTrue(orders)
        self.p.attack.receipt(orders,dict(statuses=['Ok','Rejected','Ok','Ok']),self.s['frame'])
        self.s['frame']+=8
        self.assertEqual(self.p.advance(self.s,self.player),[orders[1]])

    def test_only_player_can_unlock_or_launch_even_when_production_is_authorized(self):
        self.p.receive(1,'停止总攻',self.s)
        self.p.receive(2,'优先生产基洛夫，解除停攻，全军进攻',self.s,production_only=True)
        self.assertTrue(self.p.standing.hold)
        self.assertEqual(self.p.latest_assault,(1,'stop'))
        self.p.receive(3,'解除停攻',self.s)
        self.assertFalse(self.p.standing.hold)
        self.assertEqual(directive('等我下令'),'stop')

    def test_player_reports_and_questions_do_not_release_hold(self):
        for word in ('对面全军进攻','要不要进攻？','如果我说进攻','还记得我说的进攻吗',
                     '不要上科技','不要打字','先别上车','别撤退','敌人停止进攻了'):
            self.assertIsNone(directive(word),word)
        for word in ('别急着上，等我命令','我坦克上，你先不动','我不让你攻击了','不要擅自进攻',
                     '停止总攻','先不要派兵进攻','只守不攻','都停下','别再主动攻击'):
            self.assertEqual(directive(word),'stop',word)


class HoldEngine(driver.Engine):
    def read(self,path,k='state'):
        result=super().read(path,k)
        if k=='state':
            for i in range(10,28):
                result['objects'].append(driver.unit(i,'YTNK',self.start))
        return result


class Mailbox(unittest.TestCase):
    def test_late_offense_cannot_restart_stopped_army(self):
        run=driver.PriorityDriverTest()
        self.addCleanup(run.doCleanups)
        ask=driver.bot_driver.ask
        def send_attack(cfg,s,packet,replies,wd,wire):
            def inject(pair):
                old,result=pair
                result.update(actions=[dict(op='attack_move',units=list(range(10,28)),cell=GOAL)])
                replies.put((old,result))
            ask(cfg,s,packet,SimpleNamespace(put=inject),wd,wire)
        with (patch.object(driver,'REQUEST','别急着上，等我命令'),
              patch.object(driver,'QUESTION','我坦克上，你先不动'),
              patch.object(driver.bot_driver,'ask',send_attack)):
            engine,tactics,chats=run.simulate(release=8,engine_type=HoldEngine)
        batches=[batch['orders'] for batch in engine.orders]
        stops=[ids(b) for b in batches if any(a['op']=='stop' for a in b)]
        self.assertEqual(stops,[list(range(10,28))]*2)
        self.assertFalse([a for b in batches for a in b if a['op'] in ('move','attack_move','attack')])
        self.assertGreater(len(tactics),1)
        self.assertIn('停止主动进攻',str(tactics[-1]))
        self.assertIn('停止主动进攻',str(chats[-1]))
