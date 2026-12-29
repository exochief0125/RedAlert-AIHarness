"""Messages go through the same local inbox and handoff as the teammate window."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from chat_store import Store
from player_priority import Priority
from raid_intent import Plan, interpret, withdraw


class IntentTests(unittest.TestCase):
    def test_direct(self):
        for text in ('用防空车送工程师到对面家偷基地，车回家',
                     '工程师进防空车，然后到对面家里的基地旁边，下车偷基地，防空车回家',
                     '防空履带车送工兵去对面偷建造厂，空车回来'):
            self.assertEqual(interpret(text),Plan('yard',preferred='HTK'))
        self.assertEqual(interpret('出偷车'),Plan('yard'))
        self.assertEqual(interpret('步行去占左上角油田'),Plan('oil',(20,20),ride=False))
        self.assertEqual(interpret('用车来偷右下兵营，车不用回家'),Plan('barracks',(80,80),back=False))
        self.assertEqual(interpret('把工程师送到[23,54]下车'),Plan('drop',(23,54)))

    def test_reports_questions_and_refusals(self):
        for text in ('他要派人来偷基地','小心对面偷家','你上次偷基地用了多久？','我没让你偷基地',
                     '如果我用工程师偷基地，会怎么样','不要偷基地','别偷家','我自己派工程师去抢油田',
                     '为什么不出防空车','防空车和工兵回来了','全体进攻'):
            with self.subTest(text=text):
                self.assertIsNone(interpret(text))
                self.assertIsNone(interpret(text,'工程行动|建造厂|乘车|返家|就近'))
        self.assertTrue(withdraw('取消偷基地任务'))
        self.assertFalse(withdraw('不用坐车，工程师步行去占油井'))

    def test_handoff_only_for_latest_matching_intent(self):
        text='帮我派辆车送工兵去对面，把他们的总部收了，然后车回来'
        brief='工程行动|建造厂|乘车|返家|就近'
        self.assertIsNone(interpret(text))
        self.assertEqual(interpret(text,brief),Plan('yard'))
        self.assertIsNone(interpret('派工兵偷电厂',brief))
        self.assertIsNone(interpret(text,'工程行动|建造厂|乘车|返家|就近|乱填'))
        for newer in (False,True):
            with TemporaryDirectory() as tmp, closing(Store(Path(tmp))) as db:
                db.bind('raid')
                panel=SimpleNamespace(db=db,sid='raid',view={})
                p=Priority(None)
                state=dict(objects=[],buildable=[])
                mid=db.post('raid',text,100)
                p.poll(panel,state)
                self.assertFalse(p.active)
                if newer:
                    db.post('raid','先等我通知',103)
                db.deliver('raid',[mid],108,'收到',brief)
                p.poll(panel,state)
                self.assertEqual(p.active,not newer)
                if p.active:
                    self.assertEqual(p.operation.plan,Plan('yard'))
