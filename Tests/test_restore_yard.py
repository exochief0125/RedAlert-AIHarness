"""Isolated skirmish observations. No model or game process."""
from unittest import TestCase

from expansion import Expansion
from force_plan import ForcePlan
from player_priority import Priority
from production import BotPlayer
from test_base_route import mcv, yard
from test_force_plan import seat
from test_strike_wave import obj, GRID, HOME


class RestoreTests(TestCase):
    def setUp(self):
        self.s=seat()
        self.s['objects'].append(obj(91,'YAWEAP',3,[98,92]))
        self.priority=Priority(GRID)
        self.player=BotPlayer()
        self.plan=ForcePlan()
        self.task=Expansion(GRID)

    def step(self,dt=8,hold=False,busy=(),orders=(),limit=8):
        self.s['frame']+=dt
        self.plan.observe(self.s)
        self.task.observe(self.s,self.priority,hold)
        return self.task.advance(self.s,self.priority,self.player,self.plan,set(busy),list(orders),limit)

    def loss(self):
        self.assertFalse(self.step())
        self.s['objects'].pop(0)
        self.assertFalse(self.step())

    def request(self):
        self.loss()
        batch=self.step(80)
        self.assertEqual(batch,[dict(op='queue',product='PCV',units=[])])
        self.task.receipt(batch,dict(statuses=['Ok']),self.s['frame'])
        self.assertFalse(self.step())
        self.assertFalse(self.step(240))

    def test_empty_slot_after_previous_batch_only_once_then_deploy(self):
        self.loss()
        self.s['factories']['Vehicle']=dict(type='SCAV',queued=5,ready=0)
        self.assertFalse(self.step(96))
        self.s['factories']['Vehicle']['queued']=1
        self.assertFalse(self.step())
        self.assertEqual(self.s['_restore_mcv'],'PCV')
        orders=self.plan.reinforce(self.s,self.player)
        self.assertFalse(any(self.plan.lanes[a['product']]=='Vehicle' for a in orders))
        self.assertFalse(self.plan.steer(self.s,self.player,[dict(op='queue',product='YMIN')]))
        self.s['factories'].clear()
        batch=self.step()
        self.assertEqual(batch,[dict(op='queue',product='PCV',units=[])])
        self.task.receipt([dict(op='stop')]+batch,dict(statuses=['Ok','Ok']),self.s['frame'])
        self.assertFalse(self.step())
        self.s['factories']['Vehicle']=dict(type='PCV',queued=1)
        self.assertFalse(self.step(120))
        self.assertFalse(self.plan.steer(self.s,self.player,[dict(op=op,product='PCV')
                                                            for op in ('cancel','pause','queue')]))
        self.s['factories'].clear()
        self.s['objects'].append(mcv(5,HOME))
        self.assertEqual(self.step(),[dict(op='deploy',units=[5])])
        self.assertEqual(self.task.reserved,{5})
        self.assertFalse(self.step())
        self.s['objects'][-1]=dict(yard(6,HOME),constructing=True,hp=0)
        self.assertFalse(self.step())
        self.assertFalse(self.task.reserved)
        self.s['objects'][-1].update(constructing=False,hp=1000)
        self.assertFalse(self.step(4400))

    def test_unavailable_or_shared_or_wrong_session_never_starts(self):
        for reason in ('new','shared','incomplete','ally','other_session','rollback','other_house'):
            with self.subTest(reason=reason):
                self.setUp()
                y=self.s['objects'][0]
                if reason=='shared': y['shared']=True
                if reason=='incomplete': y['constructing']=True
                if reason=='ally': y['side']=1
                if reason!='new':
                    self.assertFalse(self.step())
                self.s['objects'].pop(0)
                if reason=='other_session': self.s['session']='next'
                if reason=='other_house': self.s['house']=2
                if reason=='rollback': self.s['frame']=0
                self.assertFalse(self.step())
                self.assertFalse(self.step(200))

    def test_spare_manual_or_packed_mcv_is_never_retasked(self):
        self.loss()
        self.s['objects'].append(mcv(5,HOME))
        self.assertFalse(self.step(88))
        self.assertFalse(self.task.reserved)
        self.s['objects'][-1].pop('deployment')
        self.assertFalse(self.step(2000))
        self.assertFalse(self.task.reserved)
        self.assertNotIn('_restore_mcv',self.s)

    def test_player_preempts_own_recovery_and_keeps_the_car(self):
        self.request()
        self.priority.req=object()
        self.s['objects'].append(mcv(5,HOME))
        self.assertFalse(self.step())
        self.priority.req=None
        self.assertFalse(self.step(2000))
        self.assertFalse(self.task.reserved)

    def test_deployment_requires_current_preview_no_enemy_fire_and_stationary_car(self):
        self.request()
        car=mcv(5,HOME)
        car['deployment'].update(site_ok=False,allowed=False,sites=[[108,90],[100,96]])
        self.s['objects'].extend([car,obj(8,'HTNK',1,[109,90],side=2)])
        self.assertEqual(self.step(),[dict(op='move',units=[5],cell=[100,96])])
        car.update(cell=[100,96],moving=True)
        car['deployment'].update(site_ok=True,allowed=True)
        self.assertFalse(self.step(70))
        car['moving']=False
        self.s['objects'][-1]['cell']=[101,96]
        self.assertFalse(self.step())
        self.s['objects'].pop()
        self.assertFalse(self.step(busy={5}))
        self.assertEqual(self.step(),[dict(op='deploy',units=[5])])

    def test_no_order_over_existing_queue_manual_pause_or_limits(self):
        self.loss()
        self.priority.locked={'Vehicle'}
        self.assertFalse(self.step(96))
        self.priority.locked.clear()
        self.assertFalse(self.step(96,hold=True))
        self.assertFalse(self.step(96,limit=0))
        self.assertFalse(self.step(orders=[dict(op='queue',product='MARA',units=[])]))
        self.player.tail['Vehicle']=[('PCV',1)]
        self.assertFalse(self.step())
        self.player.tail.clear()
        self.s['factories']['Vehicle']=dict(paused=True)
        self.assertFalse(self.step())
        self.s['factories'].clear()
        self.s['commitments']=[dict(head='SCAV',balance=300,tail=[['PCV',3000]])]
        self.assertFalse(self.step())
        self.s['commitments'].clear()
        self.s['money']=2
        self.assertFalse(self.step())
        self.s['money']=8000
        batch=self.step()
        self.assertEqual(batch,[dict(op='queue',product='PCV',units=[])])
        self.task.receipt(batch,dict(statuses=['Refused']),self.s['frame'])
        self.assertFalse(self.step(96))
        self.assertEqual(self.step(96),batch)

    def test_choose_home_faction_when_multiple_technologies_are_available(self):
        for building,code in [('YACNST','PCV'),('GACNST','AMCV'),('NACNST','SMCV'),('FACNST','FMCV')]:
            with self.subTest(code=code):
                self.setUp()
                self.s['objects'][0]['type']=building
                self.s['buildable'].extend(dict(type=t,kind=1,cost=3000,lane='Vehicle')
                                           for t in ('AMCV','SMCV','FMCV'))
                self.loss()
                self.assertEqual(self.step(96),[dict(op='queue',product=code,units=[])])
