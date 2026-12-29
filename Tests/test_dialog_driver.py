"""End to end through the actual seat loop, using transient databases and fake HTTP."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

import bot_driver
import dialog_lane
from battle_memory import Experience
from chat_store import Store
from session_context import Session, tasks
from strategy_lane import brief


class Inline:
    def __init__(self,target,args,**kw):
        self.call=lambda: target(*args)
    def start(self):
        self.call()


def state(frame):
    unit=dict(type='ETNK',kind=1,hp=200,max=395,moving=0,target=None,deployed=0,cell=[12,12])
    return dict(frame=frame,house=1,seat='ally',session='demo',
                bot=dict(active=True,domains=15,slot=2,human_house=0,player_economy=True),
                objects=[dict(unit,id=1,side=0),dict(unit,id=2,side=1)],
                buildable=[],money=1242140,power=[100,10],factories={},
                superweapons=[],survey={},timer=0,ack=None,kills=0,losses=0)


class DriverTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.wd=self.game('team-20261228-011000')
        self.sid='demo.1'

    def game(self,name):
        path=self.root/'runs'/name
        path.mkdir(parents=True)
        (path/'teammate.enabled').touch()
        (path/'spawnmap.ini').write_text('test')
        (path/'spawn.ini').write_text('[HouseCountries]\nMulti2=4\n[HouseHandicaps]\nMulti2=0\n')
        (path/'mission.json').write_text('{"name":"test","briefing":"test"}')
        return path

    def simulate(self,paused=False):
        wd,sid=self.wd,self.sid
        tick=0
        sent=[]
        chats=[]
        calls=[]
        lastseq=0
        def read(path,k='state'):
            nonlocal tick
            if k=='mission':
                return dict(name='test',briefing='test')
            tick+=1
            s=state(8 if paused else 8*tick)
            if tick in (2,6):
                with closing(Store(path)) as db:
                    db.post(sid,'守右边，暗号松针' if tick==2 else '暗号是什么？',s['frame'])
            if tick>=11:
                (path/'closed').touch()
            if lastseq:
                s['ack']=dict(seq=lastseq,frame=8*tick,statuses=['Ok'])
            return s
        def send(path,s,orders,source):
            nonlocal lastseq
            sent.append(orders)
            lastseq+=1
            return lastseq
        async def chat(cfg,prompt,role,limit,metrics,stop,seconds):
            chats.append(json.loads(prompt))
            self.assertNotIn('"tactics"',role)
            return ('守右边，收到。\n交接：电脑守玩家基地右侧' if len(chats)==1 else
                    '松针。\n交接：无')
        def tactic(cfg,prompt,role,tokens,m):
            self.assertNotIn('necessary_reply',role)
            calls.append(json.loads(prompt))
            answer=dict(strategy='守家',goal='警戒',base=[],production=[],tactics=[])
            if pending:=calls[-1].get('新协作'):
                answer.update(task=dict(source=pending[0][0],state='进行',goal='守右边'),
                              tactics=[dict(op='move',units=[1],cell=[18,18])])
            return json.dumps(answer)
        timing=SimpleNamespace(monotonic=lambda:tick*3.,time=lambda:tick*3.,sleep=lambda n:None)
        threads=SimpleNamespace(Thread=Inline,Event=threading.Event)
        config=dict(bot_driver.config(),model='fake',strategy_mode='off',min_interval_seconds=1)
        with (patch.object(bot_driver,'time',timing),patch.object(bot_driver,'config',return_value=config),
              patch.object(bot_driver,'threading',threads),patch.object(dialog_lane,'threading',threads),
              patch.object(bot_driver,'check_queue',return_value='idle'),patch.object(bot_driver,'read',read),
              patch.object(bot_driver,'real_run',return_value=True),patch.object(bot_driver,'send',send),
              patch.object(bot_driver,'stream_answer',tactic),patch.object(dialog_lane,'transfer',chat),
              patch('chat_compact.Counter.__call__',lambda _,cfg,text:len(text)),
              patch('builtins.print'),closing(Experience()) as db):
            bot_driver._drive(wd,'scope',db,False)
        return calls,chats,sent

    def test_standalone_chat_shares_agreements_and_action_memory(self):
        calls,chats,sent=self.simulate()
        self.assertEqual(len(chats),2)
        self.assertEqual(chats[0]['战况']['资金'],1242140)
        self.assertIn('松针',str(chats[1]['本局会话']))
        self.assertNotIn('松针',str(calls))
        self.assertEqual(sum('新协作' in w for w in calls),1)
        self.assertEqual(sent,[[dict(op='move',units=[1],cell=[18,18])]])
        self.assertIn('受理',str(chats[1]['战况']))
        self.assertIn('守右边',str(chats[1]['记忆']))
        with closing(Store(self.wd)) as db:
            self.assertEqual(tasks(db.db,self.sid)[0][2],'进行')
            self.assertFalse(db.unread(self.sid))
            self.assertFalse(db.agreements(self.sid))
            self.assertEqual([r[5] for r in db.rows(self.sid) if r[1]=='AI'],[1,3])
        mem=Session(self.wd,self.sid)
        mem.read({'即时':{'帧':88}},4,{},None)
        text=str(brief({'帧':88},'守家',None,context=mem.strategic))
        self.assertIn('玩家基地右侧',text)
        self.assertNotIn('松针',text)

    def test_pause_does_not_require_advancing_the_game(self):
        calls,chats,sent=self.simulate(paused=True)
        self.assertEqual((len(calls),len(chats),len(sent)),(1,2,0))
        with closing(Store(self.wd)) as db:
            self.assertFalse(db.unread(self.sid))
            self.assertEqual(len(db.agreements(self.sid)),1)

    def test_explicit_preference_survives_a_new_game_but_current_orders_do_not(self):
        with closing(Store(self.wd)) as db:
            db.bind(self.sid)
            mid=db.post(self.sid,'记住 风格=先发展科技',8)
            mem=Session(self.wd,self.sid)
            data=mem.read({'即时':{'帧':8}},mid,{'chat_pending':[mid]},None,dialog=True)
            self.assertEqual(data['玩家长期偏好']['风格'],'先发展科技')
            db.deliver(self.sid,[mid],16,'记下了','临时守桥')
        other=self.game('team-20261228-021000')
        with closing(Store(other)) as db:
            db.bind('new')
            next_mem=Session(other,'new')
            data=next_mem.read({'即时':{'帧':16}},0,{},None)
            self.assertEqual(data['玩家长期偏好']['风格'],'先发展科技')
            self.assertNotIn('临时守桥',str(data))
            self.assertFalse(db.agreements('new'))


if __name__=='__main__':
    unittest.main()
