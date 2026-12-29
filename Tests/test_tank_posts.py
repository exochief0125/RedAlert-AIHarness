"""Mirror the Twin Bridge local seat. Only a native link confirms occupation."""
from unittest import TestCase
from test_urban_guard import unit, state
from test_assault import GRID
from battle_map import Grid
from build_policy import building_advice
from field_command import FieldCommand
from player_priority import Priority
from production import BotPlayer
from mission_memory import MissionMemory
from tank_posts import TankPosts
from assault_roster import roster
from strike_wave import mobilizable


def post(i,p):
    return unit(i,'NATBNK',p,3,bunker_occupant=0,bunker_open=True,
                PassengerCount=0,TransportSpaceLeft=0)


def tank(i,p,code='LTNK'):
    return unit(i,code,p,1,bunker_id=0,bunkerable=True,mission=11)


class Bunkers(TestCase):
    def setUp(self):
        self.s=state()
        self.s['objects']=[unit(1,'YACNST',(89,168),3,0,yard=True)]
        self.s['power']=[800,400]
        self.s['buildable']=[dict(type='NATBNK',kind=3,lane='Defense',cost=300)]
        self.p=post(4577,(82,163))
        self.u=tank(11454,(83,165),'MARA')
        self.s['objects']+=[self.p,self.u]
        self.manager=TankPosts()

    def step(self,delta=8,**kw):
        self.s['frame']+=delta
        self.manager.observe(self.s)
        return self.manager.advance(self.s,**kw)

    def linked(self):
        self.p.update(bunker_occupant=self.u['id'],bunker_open=False)
        self.u.update(bunkerable=False,bunker_id=self.p['id'],deployment={'allowed':True,'bunker':True})

    def test_real_twin_bridge_first_eight_and_positions_at_12680(self):
        self.s['objects']+= [post(i,p) for i,p in ((4378,(88,163)),(4966,(85,162)),(5157,(90,173)),
            (5338,(82,160)),(5525,(81,166)),(5780,(78,160)),(6452,(78,157)))]
        self.s['objects']+= [tank(i,p) for i,p in ((5398,(82,180)),(5645,(102,166)),(5732,(94,174)))]
        self.s['objects'].append(dict(tank(11815,(98,163),'MARA'),moving=1))
        self.assertIn('NATBNK',building_advice(self.s))
        orders=self.step()
        self.assertEqual([(a['units'][0],a['target']) for a in orders],[(11454,4577),(5732,5157)])
        self.manager.receipt(orders,dict(statuses=['Ok','Ok']),self.s['frame'])
        self.assertFalse(self.step())
        self.assertEqual(self.manager.summary()['已驻车'],0)
        self.assertEqual(self.manager.summary()['进驻途中'],2)
        self.linked()
        self.assertFalse(self.step())
        self.assertEqual(self.manager.summary()['已驻车'],1)

    def test_only_actual_vehicle_and_known_dock(self):
        for updates in ({'side':1},{'shared':True},{'bunkerable':False},{'bunkerable':None},
                        {'PassengerCount':1},{'moving':1},{'target':99},{'hp':5},{'type':'YMIN'},
                        {'type':'DTRUCK'},{'type':'PCV'},{'iron_curtain_frames':90}):
            self.s['objects'][-1]=dict(self.u,**updates)
            self.assertFalse(self.step(),updates)
        self.s['objects'][-1]=self.u
        self.p['bunker_open']=False
        self.assertFalse(self.step())
        self.p.pop('bunker_open')
        self.p.pop('bunker_occupant')
        self.assertFalse(self.step())
        self.assertEqual(self.manager.summary()['状态未知'],1)

    def test_failure_timeout_and_priority(self):
        self.assertFalse(self.step(protected=[11454]))
        self.assertFalse(self.step(limit=0))
        first=self.step()
        self.manager.receipt(first,{'statuses':['Invalid']},self.s['frame'])
        self.assertFalse(self.step())
        self.assertTrue(self.step(300))
        self.assertFalse(self.step(360))
        self.assertFalse(self.manager.reserved)
        self.s['locked']=True
        self.assertFalse(self.step(700))

    def test_damage_and_full_assault_release(self):
        self.linked()
        self.assertFalse(self.step())
        self.assertFalse(mobilizable(self.u))
        self.assertEqual(roster(self.s)[0],[])
        self.assertEqual(self.step(assault=True),[dict(op='deploy',units=[11454])])
        self.assertFalse(self.step(assault=True))
        self.u.update(bunker_id=0,bunkerable=True,deployment=None)
        self.p.update(bunker_open=True,bunker_occupant=0)
        self.assertFalse(self.step())
        self.assertFalse(self.manager.reserved)
        self.assertIn(self.u,roster(self.s)[0])
        self.linked()
        self.p['hp']=22
        self.assertEqual(self.step(580),[dict(op='deploy',units=[11454])])

    def test_actual_field_command_when_player_calls_everyone(self):
        self.linked()
        self.s['objects'].extend([unit(5,'HTNK',(90,162),1),unit(6,'NACNST',(152,156),3,2)])
        priority=Priority(GRID)
        player=BotPlayer()
        field=FieldCommand(GRID)
        priority.receive(1,'全体进攻',self.s)
        def step():
            self.s['frame']+=8
            priority.publish(self.s)
            field.observe(self.s,priority)
            orders=priority.advance(self.s,player)
            return orders+field.advance(self.s,priority,player,None,MissionMemory(),orders,[])
        orders=step()
        self.assertEqual([a['op'] for a in orders if 11454 in a['units']],['deploy'])
        self.u.update(bunker_id=0,bunkerable=True,deployment=None)
        self.p.update(bunker_open=True,bunker_occupant=0)
        self.assertIn('attack_move',[a['op'] for a in step() if 11454 in a['units']])

    def test_cannot_recruit_a_ghost_or_spend_on_an_extra_empty_shell(self):
        self.s['objects'].remove(self.p)
        self.assertNotIn('NATBNK',building_advice(self.s))
        self.s['_post_busy']=[11454]
        self.assertIn('NATBNK',building_advice(self.s))
        self.s['_post_busy']=[]
        self.linked()
        self.s['objects'].extend([self.p,tank(10,(88,171))])
        self.assertIn('NATBNK',building_advice(self.s))
        self.s['objects']+= [tank(11,(92,170)),tank(12,(84,170))]
        self.assertNotIn('NATBNK',building_advice(self.s))
