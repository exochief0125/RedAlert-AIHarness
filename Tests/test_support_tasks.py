"""Local skirmish integration: one seat, one serial barracks, three missions."""
import json
from unittest import TestCase

from battle_map import Grid
from field_command import FieldCommand
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from strategy_lane import brief
from test_urban_guard import state, unit


class SupportTests(TestCase):
    def setUp(self):
        g=Grid(126,4,3,118,110)
        self.p=Priority(g)
        self.b=BotPlayer()
        self.field=FieldCommand(g)
        self.s=state()
        self.s['objects']+=[unit(3,'YAPOWR',(98,98),3,PassengerCount=0,TransportSpaceLeft=5,Online=1),
                            unit(4,'CAOILD',(106,96),3,3),unit(5,'YABRCK',kind=3)]
        self.s['power']=[210,10]

    def crew(self):
        self.s['objects']+=[unit(i,'INIT') for i in range(20,25)]
        self.s['objects']+=[unit(i,'HARP') for i in range(30,35)]+[unit(40,'YENGINEER')]

    def tick(self,orders=()):
        self.s['frame']+=24
        self.p.publish(self.s)
        self.field.observe(self.s,self.p)
        return self.field.advance(self.s,self.p,self.b,None,MissionMemory(),list(orders),[])

    def test_disjoint_assignments_and_only_observed_results_in_strategy(self):
        self.crew()
        actions=self.tick()
        self.assertEqual(actions,[dict(op='capture',units=[40],target=4),
                                  dict(op='enter',units=list(range(20,25)),target=3),
                                  dict(op='capture',units=list(range(30,35)),target=2)])
        self.assertEqual(len(self.field.protected),11)
        self.field.receipt(actions,dict(statuses=['Ok']*3),self.s['frame'])
        self.assertFalse(self.tick())
        report=self.s['support']
        self.assertEqual(report['油井']['我方'],0)
        self.assertEqual(report['生化反应炉']['在炉'],0)
        self.assertNotIn('实测驻军',report['驻军'])
        del self.s['objects'][5:]
        house,plant,oil=self.s['objects'][1:4]
        house.update(side=0,PassengerCount=5,TransportSpaceLeft=5)
        plant.update(PassengerCount=5,TransportSpaceLeft=0)
        oil.update(side=0)
        self.s['power']=[460,10]
        self.assertFalse(self.tick())
        self.assertFalse(self.field.protected)
        msg=brief({'帧':self.s['frame'],'据点与驻军':self.s['support']},'',None)[-1]
        data=json.loads(msg['content'])['据点与驻军']
        self.assertEqual(data['油井']['我方'],1)
        self.assertEqual(data['生化反应炉']['额定增电'],250)
        self.assertEqual(data['驻军']['实测驻军'],5)

    def test_empty_start_one_batch_at_a_time_then_let_main_army_train(self):
        self.assertEqual(self.tick(),[dict(op='queue',units=[],product='YENGINEER')])
        self.s['factories']['Infantry']=dict(type='YENGINEER',queued=1,ready=False)
        self.assertEqual(self.tick(),[dict(op='queue',units=[],product='INIT')]*5)
        self.assertTrue(self.field.support.wait_for_army)
        self.s['factories'].clear()
        self.s['objects'][3]['side']=0
        self.s['objects'][2].update(PassengerCount=5,TransportSpaceLeft=0)
        self.s['buildable'].append(dict(type='SCRG',kind=0,lane='Infantry',cost=600))
        self.tick()
        self.assertTrue(self.field.plan.active)
        self.assertFalse(self.field.support.issued)
        self.tick([dict(op='queue',product='SCRG',units=[])])
        self.assertFalse(self.field.support.wait_for_army)

    def test_player_control_and_current_mailbox_take_precedence(self):
        self.crew()
        self.p.locked.add('Infantry')
        self.p.delivered.add(40)
        self.p.reserved.add(30)
        self.b.routes[(31,)]=[]
        self.tick([dict(op='enter',units=[20],target=3),dict(op='stop',units=[32])])
        self.assertEqual(len(self.field.support.issued),1)
        a=self.field.support.issued[0]
        self.assertEqual((a['op'],a['target']),('capture',2))
        self.assertEqual(len(a['units']),5)
        self.assertTrue(set(a['units']).isdisjoint({20,30,31,32,40}))
        self.assertEqual(self.field.support.reserved,set(a['units']))

    def test_mailbox_limit_and_rollover(self):
        self.crew()
        self.assertFalse(self.tick([dict(op='stop',units=[100+i]) for i in range(32)]))
        self.assertFalse(self.field.protected)
        self.assertEqual(len(self.tick([dict(op='stop',units=[100+i]) for i in range(31)])),1)
        self.assertEqual(self.field.protected,{40})
        self.s['frame']=0
        self.s['session']='next game'
        self.s['objects']=self.s['objects'][:1]
        self.tick()
        self.assertFalse(self.field.protected)
        self.assertFalse(self.s['support'])

    def test_partial_garrison_rechecks_after_reactor_takes_exiting_troops(self):
        self.s['objects'][3]['side']=0
        self.s['objects']+=[unit(i,'INIT',mission=2,moving=1,destination=[101,99]) for i in range(20,23)]
        self.s['objects'][2].update(PassengerCount=2,TransportSpaceLeft=3)
        self.assertEqual(self.tick(),[dict(op='queue',product='INIT',units=[])]*2)
        self.s['objects'][2].update(PassengerCount=5,TransportSpaceLeft=0)
        self.s['objects'][1].update(side=0,PassengerCount=2,TransportSpaceLeft=8)
        del self.s['objects'][5:]
        self.assertFalse(self.tick())
        self.s['frame']+=360
        self.assertEqual(self.tick(),[dict(op='queue',product='INIT',units=[])]*3)
