"""Offline tests. Use Runtime/Python/python.exe -B Tests/test_squad_micro.py."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import bot_driver
from battle_map import Grid
from battle_memory import Experience
from squad_micro import SquadMicro, HELP
from strategy_lane import brief

GRID=Grid(128,2,2,124,120)
IDS=[1,2,3,4,5]
GOAL=[106,64]

def attack(ids=IDS,goal=GOAL):
    return dict(op='attack_move',units=ids,cell=goal)

def state():
    cells=[[x,64] for x in (64,74,84,94)]
    units=[dict(id=i,type='E2',side=0,kind=0,cell=[x,64],hp=100,max=100,
                moving=0,target=None,deployed=0) for i,x in enumerate([64,64,64,40,42],1)]
    return dict(session='test',frame=100,seat='ally',house=1,bot=dict(active=True,slot=2,
        human_house=0,domains=15,player_economy=True),objects=units,
        survey=dict(explored=cells,unknown=[],stride=4,
            terrain=[[*p,0,0,0,0,0,1,1,0,1] for p in cells]),
        timer=0,money=0,power=[10,5],factories={},superweapons=[],buildable=[],kills=0,losses=0,ack=None)


class MicroTest(unittest.TestCase):
    def setUp(self):
        self.s=state()
        self.m=SquadMicro(GRID)

    def step(self,*orders,status='Ok',dt=8):
        self.s['frame']+=dt
        out,_=self.m.batch(self.s,list(orders),[],{})
        self.m.receipt(dict(statuses=[status]*len(out)))
        return out

    def together(self,x):
        for u in self.s['objects'][:4]:
            u['cell']=[x,64]

    def test_rally_and_steps(self):
        self.assertEqual(self.step(attack()),[attack(goal=[64,64])])
        self.assertEqual(self.step(),[])
        self.assertEqual(self.m.summary()[0]['到点'],3)
        for x in (64,74,84):
            self.together(x)
            self.assertEqual(self.step(),[attack(goal=[x+10,64])])
        self.together(94)
        self.assertEqual(self.step(),[attack()])
        self.assertEqual(self.m.summary()[0]['阶段'],'冲锋')
        self.together(106)
        self.assertEqual(self.step(),[])
        self.assertFalse(self.m.plans)

    def test_contact_pause(self):
        self.step(attack())
        self.together(64)
        self.s['objects'][0].update(target=301,TargetInRange=1)
        self.assertFalse(self.step())
        self.assertEqual(self.m.summary()[0]['阶段'],'接敌')
        self.s['objects'][0]['TargetInRange']=0
        self.assertEqual(self.step()[0]['cell'],[74,64])

    def test_no_hidden_blocked_water_or_enemy_waypoint(self):
        self.together(64)
        t=self.s['survey']
        t['explored'].remove([74,64])
        for x,y,block,walk in [(72,64,1,1),(73,65,0,0),(71,65,0,1)]:
            t['terrain'].append([x,y,0,0,0,0,block,walk,1,0,1])
            t['explored'].append([x,y])
        self.s['objects'].append(dict(side=2,hp=10,id=99,cell=[71,65]))
        self.assertEqual(self.step(attack()),[attack()])
        self.assertEqual(self.m.summary()[0]['阶段'],'冲锋')

    def test_refusal_or_missing_ack(self):
        for status in ('Refused',None):
            self.m.batch(self.s,[attack()],[],{})
            self.m.receipt(dict(statuses=[status]) if status else {})
            self.assertFalse(self.m.plans)

    def test_stop_and_partial_reassign(self):
        self.step(attack())
        new=dict(op='move',units=[5],cell=[30,60])
        self.assertEqual(self.step(new),[new])
        self.assertEqual(self.m.summary()[0]['成员'],IDS[:4])
        self.together(64)
        stop=dict(op='stop',units=IDS[:4])
        self.assertEqual(self.step(stop),[stop])
        self.assertFalse(self.m.plans)

    def test_repeat_and_scout_indices(self):
        self.step(attack())
        q=dict(op='queue',units=[],product='E2')
        scout=dict(op='move',units=[6],cell=[32,63])
        out,ix=self.m.batch(self.s,[attack(IDS[::-1]),q,scout],[2],{})
        self.assertEqual((out,ix),([q,scout],[1]))
        self.assertEqual(len(self.m.plans),1)

    def test_new_target_wins(self):
        self.step(attack())
        self.together(64)
        self.step(attack(goal=[20,60]))
        self.assertEqual([p.goal for p in self.m.plans],[(20,60)])

    def test_loss_side_change_and_timeout_never_force_charge(self):
        for changes in ({'hp':0},{'side':1},{'type':'SPY'},{'deployed':1}):
            self.setUp()
            self.step(attack())
            for u in self.s['objects'][:2]:
                u.update(changes)
            self.assertFalse(self.step())
            self.assertFalse(self.m.plans)
        self.setUp()
        self.step(attack())
        self.assertFalse(self.step(dt=370))
        self.assertFalse(self.m.plans)

    def test_bypass(self):
        direct=[attack(IDS[:3]),dict(op='attack',units=IDS,target=50),dict(op='move',units=IDS,cell=GOAL)]
        for o in direct:
            self.assertEqual(self.step(o),[o])
        self.assertEqual(self.m.batch(self.s,[attack()],[],{tuple(IDS):[]})[0],[attack()])
        for change in ({'kind':1},{'type':'ENGINEER'},{'type':'JUMPJET'},{'deployed':1}):
            self.s=state()
            self.s['objects'][0].update(change)
            self.assertEqual(self.step(attack()),[attack()])
        self.assertFalse(self.m.plans)

    def test_full_mailbox_and_production(self):
        self.step(attack())
        self.together(64)
        q=dict(op='queue',units=[],product='E2')
        self.assertEqual(self.step(*[q]*32),[q]*32)
        self.assertEqual(self.step(q),[q,attack(goal=[74,64])])

    def test_regroup_once_during_long_approach(self):
        self.s['survey']={}
        self.together(64)
        self.assertEqual(self.step(attack()),[attack()])
        self.s['objects'][3]['cell']=[41,64]
        self.assertEqual(self.step(dt=48),[attack(goal=[64,64])])
        self.together(64)
        self.assertEqual(self.step(),[attack()])
        self.s['objects'][3]['cell']=[41,64]
        self.assertFalse(self.step(dt=48))

    def test_separate_squads_and_mixed_receipts(self):
        self.s['objects']+=[dict(u,id=u['id']+10) for u in self.s['objects']]
        other=[i+10 for i in IDS]
        orders=[attack(),dict(op='queue',units=[],product='E2'),attack(other)]
        sent,_=self.m.batch(self.s,orders,[],{})
        self.assertEqual(len(sent),3)
        self.m.receipt(dict(statuses=['Refused','Ok','Ok']))
        self.assertEqual(self.m.summary()[0]['成员'],other)
        self.assertEqual(len(self.m.plans),1)

    def test_stable_snapshots_even_during_slow_model_response(self):
        self.step(attack())
        self.step()
        view=self.m.summary()
        self.together(64)
        self.assertEqual(self.step(),[attack(goal=[74,64])])
        self.assertEqual(view[0]['阶段'],'集结')
        self.assertEqual(view[0]['到点'],3)
        self.assertEqual(self.m.summary()[0]['阶段'],'推进')

    def test_controlled_approach_spread(self):
        # Five walkers, same speed, uneven start, no enemies. Compare first
        # to last arrival. This measures cohesion, never pathfinding or kills.
        def march(enabled):
            s=state()
            m=SquadMicro(GRID)
            arrival={}
            target=GOAL[0]
            for step in range(120):
                if enabled:
                    orders,_=m.batch(s,[attack()] if not step else [],[],{})
                    if orders:
                        target=orders[0]['cell'][0]
                        m.receipt(dict(statuses=['Ok']))
                for u in s['objects']:
                    x=u['cell'][0]
                    u['cell'][0]+=int(x<target)-int(x>target)
                    if u['cell']==GOAL:
                        arrival.setdefault(u['id'],step+1)
                if len(arrival)==5:
                    break
                s['frame']+=8
            self.assertEqual(len(arrival),5)
            return min(arrival.values()),max(arrival.values())
        self.assertEqual(march(False),(42,66))
        self.assertEqual(march(True),(60,66))

    def test_seat_loss(self):
        self.step(attack())
        self.s['locked']=True
        self.assertFalse(self.step())
        self.assertFalse(self.m.plans)


class LoopTest(unittest.TestCase):
    def run_loop(self,enabled):
        # The actual driver, context, compiler, order file, acknowledgements and Strata turns.
        # Fake only the game publisher, clock and local model.
        class Immediate:
            def __init__(self,target,args,daemon):
                self.fn,self.args=target,args
            def start(self):
                self.fn(*self.args)
        tick=0
        requests=[]
        sent=[]
        def read(wd,key='state'):
            nonlocal tick
            if key=='mission':
                return dict(name='模拟',briefing='推进')
            tick+=1
            s=state()
            s['frame']=tick*8
            if tick>=5:
                s['objects'][3]['cell']=[64,64]
            path=wd/'orders.json'
            if path.exists():
                batch=json.loads(path.read_bytes())
                path.unlink()
                sent.extend(batch['orders'])
                s['ack']=dict(seq=batch['seq'],statuses=['Ok']*len(batch['orders']),frame=tick*8)
            if tick>=9:
                (wd/'closed').touch()
            return s
        def answer(cfg,prompt,role,limit,metrics):
            requests.append((role,json.loads(prompt)))
            tactics=[attack(goal=GRID.percent(GOAL))] if len(requests)==1 else []
            return json.dumps(dict(goal='推进',strategy='',production=[],base=[],tactics=tactics))
        cfg=dict(model='mock',min_interval_seconds=2,timeout_seconds=26,
                 strategy_mode='off',squad_micro=enabled,check_strata_queue=False)
        with (TemporaryDirectory() as tmp,closing(Experience()) as mem,
              patch.object(bot_driver,'config',return_value=cfg),patch.object(bot_driver,'read',read),
              patch.object(bot_driver,'stream_answer',side_effect=answer),
              patch('threading.Thread',Immediate),patch('time.sleep'),
              patch('time.monotonic',lambda:float(tick)),patch('builtins.print')):
            wd=Path(tmp)
            (wd/'spawnmap.ini').write_text('[Map]\nSize=0,0,128,128\nLocalSize=2,2,124,120\n')
            bot_driver._drive(wd,'mock',mem,False)
            observations=[json.loads(x) for x in (wd/'observations.jsonl').read_text(encoding='utf8').splitlines()]
        return sent,requests,observations

    def test_enabled(self):
        sent,requests,observations=self.run_loop(True)
        self.assertEqual(sent,[attack(goal=[64,64]),attack(goal=[74,64])])
        self.assertIn(HELP,requests[0][0])
        info=requests[1][1]['即时']['步兵协同'][0]
        self.assertEqual((info['到点'],info['在队'],info['阶段']),(3,5,'集结'))
        self.assertEqual(info['目标'][1:],GRID.percent(GOAL))
        report=brief(observations[1]['packet'],'推进',None)
        group=json.loads(report[-1]['content'])['步兵协同'][0]
        self.assertNotIn('成员',group)

    def test_disabled(self):
        sent,requests,_=self.run_loop(False)
        self.assertEqual(sent,[attack()])
        self.assertNotIn(HELP,requests[0][0])
        self.assertNotIn('步兵协同',requests[1][1]['即时'])


if __name__=='__main__':
    unittest.main()
