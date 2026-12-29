"""Test the actual driver + SQLite + tactics wire with a jam past the army cutoff."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_priority_driver as driver
from player_priority import Priority
from production import BotPlayer
from strategy_lane import brief
from traffic import Traffic


def congest(s,grid):
    x,y=grid.raw([35,45])
    # These air units fill the old 120-object sample before the jam appears.
    s['objects'].extend(driver.unit(i,'ZEP',[x-20,y-20]) for i in range(100,226))
    s['objects'].append(dict(driver.unit(300,'YABRCK',[x,y]),kind=3))
    cells=[(a,b) for a in range(x-1,x+3) for b in range(y-1,y+4)
           if not (x<=a<x+2 and y<=b<y+3)]
    s['objects'].extend(driver.unit(i,'HTNK',list(p)) for i,p in enumerate(cells,301))
    floor=[[a,b,0,0,0,0,0,1,1,0,1] for a in range(x-12,x+13,4) for b in range(y-12,y+13,4)]
    s['survey']=dict(explored=[p[:2] for p in floor],terrain=floor,unknown=[],stride=4)
    return s


class DriverTraffic(unittest.TestCase):
    def test_priority_production_chat_and_traffic_share_one_issuer(self):
        original=driver.Engine.read
        def read(engine,*args,**kwargs):
            s=original(engine,*args,**kwargs)
            return congest(s,engine.grid) if 'objects' in s else s
        base=driver.PriorityDriverTest()
        self.addCleanup(base.doCleanups)
        with patch.object(driver.Engine,'read',read):
            engine,tactics,chats=base.simulate(26)
        all_orders=[a for batch in engine.orders for a in batch['orders']]
        self.assertEqual([a['product'] for a in all_orders if a['op']=='queue'],['PCV'])
        self.assertTrue(any(a['op']=='move' and min(a['units'])>=301 for a in all_orders))
        self.assertTrue(all(len(b['orders'])<=32 for b in engine.orders))
        self.assertIn('出兵与通行',chats[0]['战况'])
        live=next(t['即时'] for t in tactics if '出兵与通行' in t.get('即时',{}))
        report=live['出兵与通行']
        first=report['主要堵点'][0]
        self.assertEqual(first['厂'],['兵营',300])
        self.assertEqual(len(first['位置']),3)
        self.assertTrue(first['样本ID'])
        self.assertTrue(set(first['样本ID'])<={u[0] for u in live['己方部队']['HTNK/1']})
        req=brief({'帧':100,'出兵与通行':report},'',None)
        self.assertEqual(json.loads(req[-1]['content'])['出兵与通行']['拥堵点数'],1)

    def test_never_overwrite_routes_micro_player_and_current_orders(self):
        grid=driver.Grid(126,4,3,118,110)
        s=congest(dict(frame=100,session='test',seat='ally',objects=[],
                       bot=dict(active=True,slot=2,domains=15,human_house=0),house=1),grid)
        c=Traffic(grid)
        c.observe(s)
        priority=Priority(grid)
        priority.reserved={301,302}
        priority.returning=SimpleNamespace(reserved={303,304})
        player=BotPlayer()
        player.routes[(305,306)]=[]
        micro=SimpleNamespace(plans=[SimpleNamespace(members={307,308})])
        own=[dict(op='move',units=[309,310],cell=[150,80])]
        own+=[dict(op='queue',units=[],product='INIT')]*30
        extra=c.assist(s,own,priority,player,micro)
        self.assertEqual(len(extra),1)
        self.assertTrue(set(extra[0]['units'])<={311,312,313,314})
