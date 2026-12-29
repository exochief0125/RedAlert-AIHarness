"""Offline request-level checks. Real session storage, both stream codecs, no game or HTTP."""
import asyncio
import json
from pathlib import Path
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from uuid import uuid4

import bot_driver
from chat_store import Store
import dialog_lane
from session_context import Session,inspect
import strategy_lane
from team_archive import Library


def chunk(text):
    return 'data: '+json.dumps(dict(choices=[dict(delta=dict(content=text),finish_reason='stop')]))


def local_client(text):
    client=MagicMock()
    response=client.stream.return_value.__aenter__.return_value=MagicMock()
    response.aiter_lines.return_value.__aiter__.return_value=[chunk(text)]
    return client


class Delivery(unittest.TestCase):
    def setUp(self):
        self.root=Path(__file__).resolve().parent/('.delivery-'+uuid4().hex)
        self.root.mkdir()
        self.addCleanup(self.cleanup)
        option=patch('settings_mo.read',return_value={'cross':True})
        option.start()
        self.addCleanup(option.stop)
        self.old=self.root/'runs'/'team-20261201-120000'
        self.wd=self.old.with_name('team-20261201-180000')
        for path in (self.old,self.wd):
            path.mkdir(parents=True)
            (path/'spawn.ini').write_text('[HouseCountries]\nMulti2=6\n[HouseHandicaps]\nMulti2=1')
            (path/'spawnmap.ini').write_text('[Map]')
            (path/'money-factor.txt').write_text('10')
        (self.old/'spawn_result.json').write_text('{"result":"won"}')
        (self.old/'mission.json').write_text('{"name":"Snow"}')
        (self.old/'observations.jsonl').write_text(json.dumps(dict(frame=8,session='old',
            packet=dict(资金=1000,电力产耗=[200,100])))+'\n')
        wave=dict(frame=850,持续帧=250,出发=3,剩余=1,编成={'LTNK':2,'DUNE':1},战区可见峰值={'HTNK':2},
                  战法=['两翼夹击'],原因='兵力损失过大',确认损失=1,损失型号={'DUNE':1},锁定期间可见掉血目标={},
                  曾断资=False,曾缺电=False,确认击毁=1,击毁型号={'HTNK':1},出发和撤回资金=[1200,500])
        (self.old/'wave_reviews.jsonl').write_text(json.dumps(wave)+'\n')
        self.lib=Library(self.root)
        self.addCleanup(self.lib.close)
        self.assertTrue(self.lib.import_run(self.old))
        self.open_session()
        self.packet=dict(帧=8144,资金=1234,电力产耗=[50,40],敌方数量={'HTNK':1},我方数量={'LTNK':2},
                         混编与出击=dict(主力='重组中',无关大表='x'*5000,
                         本局攻势受挫=[dict(受挫=3,地点=[45,50],对策='暂停同案，换战区或重组火力')],
                         上波结果=dict(同区累计受挫=3,出发与剩余=[45,30],原因='兵力损失过大')))

    def cleanup(self):
        for p in sorted(self.root.rglob('*'),reverse=True):
            p.rmdir() if p.is_dir() else p.unlink()
        self.root.rmdir()

    def open_session(self):
        self.sid='local'
        self.chat=Store(self.wd)
        self.addCleanup(self.chat.close)
        self.chat.bind(self.sid)
        self.memory=Session(self.wd,self.sid)
        self.cfg=dict(_memory=self.memory,_chat_sid=self.sid,model='offline',
                      strategy_mode='advisory',timeout_seconds=10)

    def last(self,kind):
        _,actual,body=inspect(self.chat.db,self.sid)
        self.assertEqual(actual,kind)
        return json.loads(body['messages'][-1]['content'])

    def tactic(self,packet,wire=None):
        replies=queue.Queue()
        s=dict(frame=packet['帧'],session=self.sid)
        answer=dict(strategy='侦察',goal='先侦察',base=[],production=[],tactics=[])
        with (patch('bot_driver.check_queue',return_value='idle'),patch('commander.auth',return_value={}),
              patch('commander.requests.Session') as stream,patch('bot_driver.record')):
            client=stream.return_value.__enter__.return_value
            response=client.post.return_value.__enter__.return_value
            response.status_code=200
            response.iter_lines.return_value=[chunk(json.dumps(answer)).encode()]
            bot_driver.ask(self.cfg,s,packet,replies,self.wd,wire or {'即时':packet})
            result=replies.get_nowait()[1]
            self.assertNotIn('error',result)
            self.assertTrue(result['metrics']['request_saved'])
            self.assertEqual(self.last('决策'),json.loads(client.post.call_args.kwargs['json']['messages'][-1]['content']))
        return self.last('决策'),result['metrics']

    def review(self,packet,text,lane=None,now=20,options=None,stale=False):
        forces=packet.get('混编与出击',{})
        if options is None:
            options={'目标':{},'本局攻势受挫':forces.get('本局攻势受挫'),
                     '上波结果':[dict(forces['上波结果'],帧=packet['帧']-10)] if forces.get('上波结果') else []}
        lane=lane or strategy_lane.StrategyLane(self.cfg,0)
        with patch('strategy_lane.threading.Thread') as thread:
            self.assertTrue(lane.offer(self.cfg,dict(packet,_battle_options=options),'',now,now+10))
            cfg,messages,*_=thread.call_args.kwargs['args']
        metrics=cfg.pop('_evidence')
        with patch('strategy_lane.auth',return_value={}):
            answer=asyncio.run(strategy_lane.generate(local_client(text),cfg,messages,256,metrics))
        lane.results.put(('ok',answer,metrics))
        result=lane.tick(now+1,packet['帧']+500*stale,now+10)
        return self.last('战略'),result,lane

    def talk(self,packet,question='你从这次进攻吸取了哪些教训'):
        mid=self.chat.post(self.sid,question,packet['帧'])
        s=dict(frame=packet['帧'],objects=[],factories={},money=packet['资金'],power=packet['电力产耗'])
        job=dict(kind='聊天',frame=s['frame'],s=s,packet=packet,plan='重组',report=None,activity=[],upto=mid)
        conversation=dialog_lane.Conversation(self.wd,self.sid)
        results=queue.Queue()
        with (patch('chat_compact.Counter.__call__',lambda _,cfg,text:len(text)),
              patch('strategy_lane.auth',return_value={}),patch('httpx.AsyncClient') as client):
            client.return_value.__aenter__.return_value=local_client('我准备先侦察守军。\n交接：无')
            dialog_lane.worker(conversation,self.cfg,job,results,threading.Event(),lambda cfg:'idle')
        *_,end=list(results.queue)
        self.assertEqual(end[1]['state'],'ok',end)
        self.assertFalse(end[1]['brief'])
        return self.last('聊天'),end[1]['metrics']

    def test_same_evidence_in_three_journals_and_panel(self):
        summary=self.packet['混编与出击']['上波结果']
        wave=SimpleNamespace(lessons=[dict(frame=7592,summary=summary)])
        bot_driver.annotate_wave(wave,dict(frame=1,确认击毁=8))
        bot_driver.annotate_wave(wave,dict(frame=7592,确认损失=10,损失型号={'GGI':5,'E1':4,'ROBO':1}))
        self.assertNotIn('确认击毁下限',summary)
        wire,m=self.tactic(self.packet)
        examples=wire['记忆']['往局经验']
        self.assertIn('HTNK',str(examples))
        info,review,_=self.review(self.packet,'【稳推】\n给队友：我会先补侦，避免再从同一处硬冲。')
        self.assertEqual(info['往局经验'],examples)
        self.assertTrue(review['explanation'])
        data,dm=self.talk(self.packet)
        self.assertEqual(data['记忆']['往局经验'],examples)
        self.assertEqual(data['战况']['混编与出击']['本局攻势受挫'],info['本局攻势受挫'])
        self.assertEqual(data['战况']['混编与出击']['上波结果']['出发与剩余'],[45,30])
        self.assertEqual(data['战况']['混编与出击']['上波结果']['确认损失下限'],10)
        self.assertEqual(info['上波结果'][-1]['确认损失下限'],10)
        self.assertEqual(wire['即时']['混编与出击']['上波结果']['确认损失下限'],10)
        for metrics in (m,review['metrics'],dm):
            self.assertEqual(metrics['past_lessons'],len(examples))
            self.assertEqual(metrics['setback_areas'],1)
        snapshot=json.loads(self.chat.db.execute('SELECT body FROM memory_view').fetchone()[0])
        self.assertEqual(snapshot['本轮记忆']['往局经验'],examples)
        self.assertEqual(snapshot['本轮记忆']['本局攻势受挫'],info['本局攻势受挫'])
        self.assertFalse(self.chat.agreements(self.sid))

    def test_opening_then_one_setback_no_extra_chatter_or_orders(self):
        opening=dict(self.packet,帧=100,敌方数量={},混编与出击={})
        self.tactic(opening)
        msg='【稳推】\n给队友：我先探敌军再决定从哪条路进攻。'
        info,first,lane=self.review(opening,msg)
        self.assertTrue(info['往局经验'])
        self.assertTrue(first['explanation'])
        self.assertFalse(self.review(opening,msg,lane,120)[1]['explanation'])
        self.assertTrue(self.review(self.packet,msg,lane,220)[1]['explanation'])
        self.assertFalse(self.review(self.packet,msg,lane,320)[1]['explanation'])
        for text in ('【稳推】\n我先侦察。','【稳推】\n给队友：交接：调动车队。'):
            self.assertFalse(self.review(opening,text)[1]['explanation'])
        self.assertFalse(self.review(opening,msg,stale=True)[1]['explanation'])
        self.assertFalse(self.review(dict(opening,玩家优先任务='停止进攻'),msg)[1]['explanation'])
        self.cfg['strategy_mode']='shadow'
        self.assertFalse(self.review(opening,msg)[1]['explanation'])

    def test_hidden_history_and_empty_contact_do_not_mask_local_failures(self):
        self.tactic(self.packet)
        empty=dict(self.packet,敌方数量={})
        self.assertNotIn('往局经验',self.talk(empty)[0]['记忆'])
        self.lib.hide(self.old.name)
        wire,m=self.tactic(self.packet)
        self.assertNotIn('往局经验',wire.get('记忆',{}))
        self.assertNotIn('往局经验',self.memory.strategic)
        self.assertEqual((m['past_lessons'],m['setback_areas']),(0,1))
        self.assertNotIn('往局经验',self.review(self.packet,'【稳推】')[0])
        self.assertNotIn('往局经验',self.talk(self.packet)[0]['记忆'])
