"""Player priority through _drive, real SQLite messages and real mailbox writes.

The model and engine are deterministic stand-ins. An admission ACK precedes
execution by one observation, just like the offline VERA bridge.
"""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bot_driver
import dialog_lane
from battle_map import Grid
from battle_memory import Experience
from chat_store import Store


REQUEST='出个基地，然后拉中展开，扩张'
QUESTION='基地车现在造到哪了？'
OLD_PLAN='继续生产加特林坦克'
VEHICLES=('YTNK','QTNK','PCV')


class Inline:
    def __init__(self,target,args,**kwargs):
        self.call=lambda:target(*args)

    def start(self):
        self.call()


def unit(uid,code,cell,**fields):
    return dict(id=uid,type=code,cell=cell,side=0,kind=3 if code=='YACNST' else 1,
                hp=500,max=500,moving=0,target=None,deployed=0,**fields)


class Engine:
    """Only the seat's Vehicle lane and the resulting MCV exist in this fixture."""
    def __init__(self,wd):
        self.wd=wd
        self.sid='vehicle.1'
        self.tick=0
        self.grid=Grid.read(wd/'spawnmap.ini')
        self.start=self.grid.raw([25,75])
        self.center=self.grid.raw([50,50])
        self.queue=['YTNK']*5+['QTNK']*5
        self.orders=[]
        self.execution=[]
        self.ack=None
        self.position=self.yard=None
        self.hold=[]
        self.empty_frame=None
        self.status=[]

    def advance(self,action):
        op=action['op']
        if op=='cancel':
            t=action['product']
            # The actual factory removes a matching queued copy before the head.
            if t in self.queue[1:]:
                self.queue.pop(self.queue.index(t,1))
            elif self.queue and self.queue[0]==t:
                self.queue.pop(0)
        elif op=='queue':
            self.queue.append(action['product'])
        elif op=='move' and action['units']==[40]:
            self.position=action['cell']
        elif op=='deploy' and action['units']==[40]:
            self.yard,self.position=self.position,None

    def read(self,path,k='state'):
        if k=='mission':
            return dict(name='扩张',briefing='建立分基地')
        self.tick+=1
        frame=self.tick*8
        for a in self.execution:
            self.advance(a)
        self.execution=[]
        mailbox=path/'orders.json'
        if mailbox.exists():
            order=json.loads(mailbox.read_bytes())
            mailbox.unlink()
            self.orders.append(order)
            self.execution=order['orders']
            self.ack=dict(seq=order['seq'],frame=frame,statuses=['Ok']*len(self.execution))
        if self.tick>1:
            with closing(Store(path)) as db:
                if self.tick in (2,12):
                    db.post(self.sid,REQUEST if self.tick==2 else QUESTION,frame)
                self.status.append(db.panel()[1].get('priority',''))
        if self.tick>=34:
            (path/'closed').touch()
        if not self.queue and self.empty_frame is None:
            self.empty_frame=frame
        if self.tick>=18 and self.queue and self.queue[0]=='PCV':
            self.queue.pop(0)
            self.position=self.start
        objects=[unit(1,'YACNST',self.grid.raw([24,74]),yard=True)]
        if self.position:
            objects.append(unit(40,'PCV',self.position,
                                deployment=dict(into='YACNST',yard=True,allowed=True,site_ok=True,sites=[])))
        if self.yard:
            objects.append(unit(41,'YACNST',self.yard,yard=True))
        factories,commitments={},[]
        if self.queue:
            head=self.queue[0]
            factories['Vehicle']=dict(type=head,queued=len(self.queue),progress=41,ready=0,sites=[])
            commitments.append(dict(head=head,balance=100,tail=[[t,600] for t in self.queue[1:]]))
        return dict(frame=frame,session='vehicle',seat='ally',house=1,
            bot=dict(active=True,slot=2,domains=15,human_house=0,player_economy=True),
            objects=objects,money=50000,power=[500,100],superweapons=[],survey={},timer=0,
            ack=self.ack,kills=0,losses=0,factories=factories,commitments=commitments,
            buildable=[dict(type=t,kind=1,lane='Vehicle',cost=3000 if t=='PCV' else 600)
                       for t in VEHICLES])


class PriorityDriverTest(unittest.TestCase):
    def simulate(self,release,engine_type=Engine,late_product='YTNK'):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        wd=Path(tmp.name)/'runs'/'team-20261228-012000'
        wd.mkdir(parents=True)
        (wd/'teammate.enabled').touch()
        (wd/'mission.json').write_text('{"name":"test","briefing":"test"}')
        (wd/'spawn.ini').write_text('[HouseCountries]\nMulti2=4\n[HouseHandicaps]\nMulti2=0\n')
        (wd/'spawnmap.ini').write_text('[Map]\nSize=0,0,124,124\nLocalSize=3,6,118,108\n')
        engine=engine_type(wd)
        tactics,chats=[],[]
        real_ask=bot_driver.ask
        def hold_first(cfg,s,packet,replies,path,wire):
            if not tactics:
                # Keep the original frame, inventory, strategy and revision in the
                # real compiled reply. While it is pending no model slot is free.
                sink=SimpleNamespace(put=lambda pair:engine.hold.append((replies,pair)))
                real_ask(cfg,s,packet,sink,path,wire)
            else:
                real_ask(cfg,s,packet,replies,path,wire)
        def read(*args):
            s=engine.read(*args)
            if engine.tick==release:
                for replies,pair in engine.hold:
                    replies.put(pair)
            return s
        def strategy(self,wire):
            wire['战略参考']={'版本':1,'观测帧':8,'建议':OLD_PLAN}
        def tactic(cfg,prompt,role,tokens,metrics):
            tactics.append(json.loads(prompt))
            batch=[dict(op='queue',product=late_product,count=5)] if len(tactics)==1 else []
            return json.dumps(dict(strategy=OLD_PLAN,goal='补充装甲',production=batch,base=[],tactics=[]))
        async def chat(cfg,text,role,limit,metrics,stop,seconds):
            chats.append(json.loads(text))
            return '收到。\n交接：电脑生产基地车并拉中展开' if len(chats)==1 else '我正在核实进度。\n交接：无'
        threads=SimpleNamespace(Thread=Inline,Event=threading.Event)
        timing=SimpleNamespace(monotonic=lambda:engine.tick*3.,time=lambda:engine.tick*3.,sleep=lambda _:None)
        config=dict(bot_driver.config(),model='offline-test',strategy_mode='advisory',min_interval_seconds=1,
                    check_strata_queue=True,vision=False,squad_micro=False)
        with (patch.object(bot_driver,'config',return_value=config),patch.object(bot_driver,'real_run',return_value=True),
              patch.object(bot_driver,'threading',threads),patch.object(dialog_lane,'threading',threads),
              patch.object(bot_driver,'time',timing),patch('teammate_panel.time',timing),
              patch.object(bot_driver,'read',read),
              patch.object(bot_driver,'ask',hold_first),patch.object(bot_driver,'stream_answer',tactic),
              patch.object(bot_driver.StrategyLane,'attach',strategy),
              patch.object(bot_driver.StrategyLane,'offer',return_value=False),
              patch.object(bot_driver,'check_queue',return_value='idle'),patch.object(dialog_lane,'transfer',chat),
              patch('chat_compact.Counter.__call__',lambda c,cfg,text:len(text)),
              patch('requests.Session',side_effect=AssertionError('no network')),
              patch('builtins.print'),closing(Experience()) as db):
            bot_driver._drive(wd,'scope',db,False)
        return engine,tactics,chats

    def verify(self,engine,tactics,release):
        self.assertTrue(tactics)
        self.assertIn(OLD_PLAN,str(tactics[0]))
        self.assertNotIn('玩家优先任务',tactics[0])
        self.assertTrue(engine.hold)
        self.assertEqual(engine.hold[0][1][1]['actions'][0]['product'],'YTNK')
        sent=[(batch['frame'],a) for batch in engine.orders for a in batch['orders']]
        cancels=[a['product'] for _,a in sent if a['op']=='cancel']
        self.assertEqual(cancels,['YTNK']*4+['QTNK']*5+['YTNK'])
        queued=[(frame,a['product']) for frame,a in sent if a['op']=='queue']
        self.assertEqual([p for _,p in queued],['PCV'])
        self.assertIsNotNone(engine.empty_frame)
        self.assertGreaterEqual(queued[0][0],engine.empty_frame)
        self.assertLess(queued[0][0],release*8)
        self.assertEqual([a['cell'] for _,a in sent if a['op']=='move'],[engine.center])
        self.assertEqual([a['units'] for _,a in sent if a['op']=='deploy'],[[40]])
        self.assertEqual(engine.yard,engine.center)
        self.assertTrue(any('基地车' in text for text in engine.status))
        with closing(Store(engine.wd)) as db:
            self.assertFalse(db.unread(engine.sid))
            self.assertEqual([r[2] for r in db.rows(engine.sid) if r[1]=='玩家'],[REQUEST,QUESTION])

    def test_priority_moves_while_model_busy_and_followup_reads_verified_head(self):
        engine,tactics,chats=self.simulate(release=8)
        self.verify(engine,tactics,8)
        self.assertEqual(len(chats),2)
        self.assertIn('PCV',chats[1]['战况']['玩家优先任务'])
        self.assertIn('41%',chats[1]['战况']['玩家优先任务'])
        self.assertIn('我（AI席位）',chats[1]['战况']['执行人'])
        self.assertTrue(any('玩家优先任务' in p for p in tactics[1:]))

    def test_named_orders_reach_mailbox_before_model_returns(self):
        # Reproduce the two live player messages with a busy serial queue.
        # The delayed assistant even talks about an unrelated MCV.
        for request,code,price,line,old,n in (
                ('出基洛夫啊','ZEP',2400,'Vehicle','APOC',6),
                ('出辐射兵','DESO',950,'Infantry','SHK',3)):
            class Serial(Engine):
                def __init__(self,wd):
                    super().__init__(wd)
                    self.queue=[old]*n

                def read(self,path,k='state'):
                    s=super().read(path,k)
                    if k!='state':
                        return s
                    if line=='Infantry' and s['factories']:
                        s['factories'][line]=s['factories'].pop('Vehicle')
                    s['buildable'] += [dict(type=t,cost=p,kind=int(line=='Vehicle'),lane=line)
                                       for t,p in ((code,price),(old,600))]
                    return s
            with (self.subTest(code=code),patch(__name__+'.REQUEST',request),
                  patch(__name__+'.QUESTION','刚才那批在造了吗？')):
                engine,_,chats=self.simulate(8,Serial,old)
                self.assertEqual(engine.hold[0][1][1]['actions'][0]['product'],old)
                sent=[(b['frame'],a) for b in engine.orders for a in b['orders']]
                self.assertEqual([a['product'] for _,a in sent if a['op']=='cancel'],[old]*n)
                self.assertEqual([a['product'] for _,a in sent if a['op']=='queue'],[code]*5)
                self.assertTrue(all(engine.empty_frame<=f<64 for f,a in sent if a['op']=='queue'))
                self.assertEqual(engine.queue,[code]*5)
                facts=chats[0]['战况']
                choice=facts['生产核对']['本帧品种'][code]
                self.assertEqual((choice['当前'],choice['单价'],choice['我方在场']),('可造',price,0))
                self.assertIn(code+'×5',facts['玩家优先任务'])
                self.assertIn(code,chats[-1]['战况']['生产核对']['本帧品种'])

    def test_order_from_before_the_task_cannot_reoccupy_the_released_lane(self):
        engine,tactics,chats=self.simulate(release=26)
        self.verify(engine,tactics,26)
        self.assertEqual(len(chats),1)
        self.assertEqual([r[2] for r in chats[0]['请回复']],[REQUEST,QUESTION])
        self.assertIn('建造厂',chats[0]['战况']['玩家优先任务'])
        self.assertIn('我（AI席位）',chats[0]['战况']['执行人'])


if __name__=='__main__':
    unittest.main()
