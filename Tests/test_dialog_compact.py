"""Independent chat and deferred compaction. No network or live game."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from chat_compact import Conversation, LIMIT, SUMMARY_LIMIT
from chat_store import Store, archived_chat


class DialogCompact(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.wd=Path(temp.name)
        self.sid='one'
        self.db=Store(self.wd)
        self.addCleanup(self.db.close)
        self.db.bind(self.sid)
        self.c=Conversation(self.wd,self.sid)
        network=patch('chat_compact.requests.Session',side_effect=AssertionError('HTTP forbidden'))
        network.start()
        self.addCleanup(network.stop)

    def post(self,text):
        return self.db.post(self.sid,text,20)

    def fill(self):
        self.post('长期偏好：优先守桥')
        for i in range(22):
            self.post(str(i)+'x'*1000)
        self.db.complete(self.sid,self.db.latest(self.sid),30,None)

    def test_snapshot_does_not_include_a_new_arrival(self):
        upto=self.post('谁在守桥？')
        next_id=self.post('再给我两辆车')
        m={}
        block,end,task=self.c.dialog({},m,upto)
        self.assertEqual((end,m['chat_pending'],task),(upto,[upto],None))
        self.assertEqual(block['消息'],[[upto,'玩家','谁在守桥？']])
        self.db.complete(self.sid,end,31,'步兵守桥')
        self.assertEqual(self.db.pending_ids(self.sid,next_id),[next_id])
        self.assertEqual(self.c.dialog({}, {},upto),(None,0,None))

    def test_worker_counts_tokens_not_chinese_bytes_and_caches_stable_text(self):
        for _ in range(12):
            last=self.post('中'*1000)
        m={}
        cfg=dict(model='mock')
        response=MagicMock(status_code=200)
        response.json.return_value={'count':12200}
        with patch('chat_compact.requests.Session',new_callable=MagicMock) as factory, \
                patch('chat_compact.auth',return_value={}),ThreadPoolExecutor(max_workers=1) as pool:
            post=factory.return_value.__enter__.return_value.post
            post.return_value=response
            block,end,task=pool.submit(self.c.dialog,cfg,m,last).result()
            self.assertIsNone(task)
            self.assertEqual(end,last)
            self.assertEqual(len(block['消息']),12)
            self.assertEqual(m['chat_tokens'],12200)
            self.assertFalse(m['chat_estimated'])
            self.db.complete(self.sid,last,31,None)
            self.assertIsNone(pool.submit(self.c.maintenance,cfg,{}).result())
            self.assertEqual(post.call_count,1)

    def test_missing_tokenizer_falls_back_without_losing_the_oldest_unread(self):
        for _ in range(12):
            last=self.post('中'*1000)
        m={}
        with patch('chat_compact.requests.Session',side_effect=OSError()),ThreadPoolExecutor(max_workers=1) as pool:
            block,end,_=pool.submit(self.c.dialog,{},m,last).result()
        self.assertTrue(m['chat_estimated'])
        self.assertEqual(block['消息'][0][0],1)
        self.assertLess(end,last)
        self.assertLessEqual(m['chat_tokens'],LIMIT)

    def test_long_unread_backlog_is_delivered_oldest_first(self):
        ids=[self.post(str(i)+'部队'*700) for i in range(16)]
        self.assertIsNone(self.c.maintenance({},{}))
        received=[]
        while self.db.unread(self.sid):
            m={}
            block,end,task=self.c.dialog({},m,ids[-1])
            self.assertTrue(m['chat_pending'])
            self.assertEqual(m['chat_pending'][0],ids[len(received)])
            self.assertTrue(set(m['chat_pending'])<={row[0] for row in block['消息']})
            self.assertLessEqual(m['chat_tokens'],LIMIT)
            if task:
                self.assertLess(task[1],m['chat_pending'][0])
            received.extend(m['chat_pending'])
            self.db.complete(self.sid,end,40,None)
        self.assertEqual(received,ids)
        self.assertIsNotNone(self.c.maintenance({},{}))

    def test_response_precedes_compaction_and_originals_survive(self):
        self.fill()
        last=self.post('守桥了吗？')
        m={}
        block,end,task=self.c.dialog({},m,last)
        self.assertEqual(end,last)
        self.assertLess(task[1],last)
        self.assertEqual(task,self.c.maintenance({},{}))
        self.assertEqual(block,archived_chat(self.wd,dict(m,chat_sid=self.sid,chat_upto=end)))
        self.assertIn('长期偏好：优先守桥',task[2])
        self.assertNotIn('守桥了吗？',task[2])
        self.db.complete(self.sid,last,50,'正在守桥')
        new=self.post('进展如何？')
        def stream(cfg,text,role,limit,metrics):
            self.assertEqual(limit,SUMMARY_LIMIT)
            self.assertEqual(cfg['_prior_turns'],[])
            metrics.update(output_tokens=12,finish_reason='stop')
            return '玩家要求守桥。'
        self.c.compact(dict(_summary_stream=stream),task,{})
        latest,_,_=self.c.dialog({}, {},new)
        self.assertEqual(latest['前文摘要'],'玩家要求守桥。')
        self.assertEqual(latest['消息'][-1],[new,'玩家','进展如何？'])
        self.assertEqual(self.db.rows(self.sid)[0][2],'长期偏好：优先守桥')

    def test_old_summary_cannot_hide_unread_or_advance_maintenance(self):
        first=self.post('先守这里')
        self.db.compact(self.sid,0,first,'旧摘要',3)
        self.assertIsNone(self.c.maintenance({},{}))
        self.assertEqual(self.c.dialog({}, {},first)[0]['消息'],[[first,'玩家','先守这里']])

    def test_cancelled_summary_keeps_pending_and_raw_history(self):
        self.fill()
        task=self.c.maintenance({}, {})
        new=self.post('守哪里？')
        def abort(*args):
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            self.c.compact(dict(_summary_stream=abort),task,{})
        self.assertEqual(self.db.summary(self.sid)[0],0)
        m={}
        block,end,next_task=self.c.dialog({},m,new)
        self.assertIsNone(next_task)
        self.assertEqual(m['chat_pending'],[new])
        self.assertEqual(block['消息'][-1][0],new)
        self.assertEqual(end,new)


if __name__=='__main__':
    unittest.main()
