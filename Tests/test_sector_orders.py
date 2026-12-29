"""Model percent coordinates, scout borders and mixed-force handoff."""
import asyncio
from dataclasses import asdict
from unittest import TestCase
from unittest.mock import MagicMock, patch

import radar
import spatial
import strategy_lane
from air_sortie import AirSortie
from battle_map import Grid, region, translate
from field_command import FieldCommand
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from scout_contact import Recon
from test_force_plan import seat,wave
from test_strike_wave import obj,GRID,GOAL,HOME
from vision_lane import Vision


class ReviewMap(TestCase):
    def setUp(self):
        self.grid=Grid(125,2,4,121,72)
        self.index=dict(bounds=asdict(self.grid),sites={})
        self.cfg=dict(model='offline',strategy_mode='advisory',min_interval_seconds=2,
                      vision_images=True,vision_strategy=True,vision_interval=0)
        self.vision=self.cfg['_vision']=Vision(self.cfg,'.')
        self.old=spatial.build(dict(frame=21760,objects=[]),self.index)
        self.vision.view=self.old
        p=self.grid.raw([83.9,50.7])
        self.state=dict(frame=22016,objects=[obj(5,'NAWEAP',3,p,side=2)],
                        survey=dict(frame=22008,explored=[p]))
        self.packet=dict(帧=22016,地图索引=self.index,_battle_options={'目标':{}})

    def offer(self,**flags):
        lane=strategy_lane.StrategyLane(self.cfg,0)
        for key,value in flags.items():
            setattr(lane,key,value)
        with patch('strategy_lane.threading.Thread') as launch:
            self.assertTrue(lane.offer(self.cfg,self.packet,'',20,22,state=self.state))
            cfg,messages,deadline,stop,_=launch.call_args.kwargs['args']
        self.assertEqual(deadline,22.8)
        return cfg,messages,deadline,stop

    def test_review_gets_its_own_frame_without_a_second_tactical_capture(self):
        # The audit is taken before attachment. Inspect the outgoing content too.
        cfg,messages,deadline,stop=self.offer()
        audit=[]
        cfg['_audit']=lambda f,k,b:audit.append(b['messages'][-1]['content']) is None
        client=MagicMock()
        response=MagicMock(status_code=200)
        client.stream.return_value.__aenter__.return_value=response
        async def lines():
            yield 'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}'
        response.aiter_lines=lines
        meta={}
        with patch('strategy_lane.CLOCK',return_value=20), patch('strategy_lane.auth',return_value={}), \
             patch('strategy_lane.status',return_value={'requests':[]}), \
             patch('radar.draw',wraps=radar.draw) as draw, patch.object(self.vision,'capture') as capture:
            result=asyncio.run(strategy_lane.dispatch(client,cfg,messages,deadline,stop,meta))
        self.assertEqual(result,('ok','ok'))
        capture.assert_not_called()
        view=draw.call_args.args[0]
        self.assertEqual((view['frame'],view['stamp'],view['threats']['B3']),(22016,22008,1))
        content=client.stream.call_args.kwargs['json']['messages'][-1]['content']
        self.assertEqual(audit,[content[0]['text']])
        self.assertTrue(content[1]['image_url']['url'].startswith('data:image/png;base64,'))
        self.assertEqual(meta['map_frame'],22016)
        self.assertGreater(meta['map_bytes'],0)
        self.assertIs(self.vision.view,self.old)
        self.assertEqual(self.vision.turn,0)
        self.assertFalse(self.vision.previous or self.vision.last_enemy)
        self.assertNotIn('frontiers',self.index)
        self.assertFalse(self.vision.image(21760))

    def test_review_reuses_only_the_matching_view_and_never_resends_it(self):
        cfg,*_=self.offer()
        snapshot=cfg['_map_snapshot']
        self.assertFalse(self.vision.image(22024,strategy=True,snapshot=snapshot))
        self.vision.view=spatial.build(self.state,self.index)
        with patch('spatial.build') as build:
            self.assertTrue(self.vision.image(22016,strategy=True,snapshot=snapshot))
            self.assertFalse(self.vision.image(22016,strategy=True,snapshot=snapshot))
            build.assert_not_called()

    def test_disabled_or_deferred_reviews_do_not_build_an_image(self):
        for flags in (dict(text_only=True),dict(catch_up=True)):
            cfg,*_=self.offer(**flags)
            self.assertIsNone(cfg['_vision'])
            self.assertNotIn('_map_snapshot',cfg)
        cfg,*_=self.offer()
        with patch('spatial.build') as build:
            for key,value in (('strategy',False),('enabled',False),('strategy_miss',True),
                              ('blocked_until',float('inf'))):
                with patch.object(self.vision,key,value):
                    self.assertFalse(self.vision.image(22016,strategy=True,snapshot=cfg['_map_snapshot']))
            build.assert_not_called()

    def test_busy_or_expiring_requests_skip_rendering_and_inference(self):
        for now,requests,expected in ((20,[dict(state='running')],'busy'),(21.4,[],'skipped')):
            cfg,messages,deadline,stop=self.offer()
            with patch('strategy_lane.CLOCK',return_value=now), \
                 patch('strategy_lane.status',return_value=dict(requests=requests)), \
                 patch.object(self.vision,'image') as image,patch('strategy_lane.generate') as generate:
                result=asyncio.run(strategy_lane.dispatch(None,cfg,messages,deadline,stop,{}))
            self.assertEqual(result,(expected,''))
            image.assert_not_called()
            generate.assert_not_called()

    def test_render_time_never_extends_the_review_deadline(self):
        cfg,messages,deadline,stop=self.offer()
        with patch('strategy_lane.CLOCK',side_effect=[20,20,21.4]), \
             patch('strategy_lane.status',return_value=dict(requests=[])), \
             patch.object(self.vision,'image',return_value={}) as image, \
             patch('strategy_lane.generate') as generate:
            result=asyncio.run(strategy_lane.dispatch(None,cfg,messages,deadline,stop,{}))
        self.assertEqual(result,('skipped',''))
        image.assert_called_once()
        generate.assert_not_called()


class MapOrders(TestCase):
    def test_all_front_markers_cross_into_the_named_zone(self):
        g = Grid(150,2,5,146,139)
        index = dict(bounds=asdict(g),sites={})
        p = [100,156]
        q = [108,156]
        self.assertEqual(region(g.percent(p))[:2],'B1')
        self.assertEqual(region(g.percent(q))[:2],'B2')
        s = dict(frame=10,objects=[],survey=dict(stride=8,explored=[p],unknown=[q],
                 terrain=[[*p,0,0,0,0,0,1,1,0]]))
        view = spatial.build(s,index)
        index['frontiers'] = {k:v[0] for k,v in view['front'].items()}
        cmd,err = translate([dict(op='scout',units=[8],landmark='FB2')],{'_map':index},s,{})
        self.assertFalse(err)
        self.assertEqual(cmd[0]['cell'],q)
        self.assertEqual(view['tips']['FB2'],g.percent(q))

    def test_alternate_entry_after_one_exploration_order(self):
        g = Grid(150,2,5,146,139)
        index = dict(bounds=asdict(g),sites={})
        known = [[128,150],[152,150]]
        goals = [[x+8,y] for x,y in known]
        s = dict(frame=10,objects=[],survey=dict(stride=8,explored=known,unknown=goals,
                 terrain=[[*p,0,0,0,0,0,1,1,0] for p in known]))
        first = spatial.build(s,index)['front']['FB2'][0]
        nxt = spatial.build(s,index,recent=[first])['front']['FB2'][0]
        self.assertCountEqual([first,nxt],goals)

    def test_recon_feedback_roundtrips_to_screen_percent(self):
        g = Grid(125,2,4,121,72)
        goal = g.raw([12,20])
        self.assertEqual(goal,[35,127])
        s=seat()
        s['objects'].extend([obj(3,'GAAIRC',3,HOME),obj(5,'YDOG'),obj(6,'ORCA',2,HOME,Ammo=1)])
        air,recon=AirSortie(),Recon()
        for ctrl,i in [(air,6),(recon,5)]:
            orders=[dict(op='move',units=[i],cell=goal)]
            ctrl.batch(s,orders,[0])
            ctrl.receipt(orders,dict(statuses=['Ok']),s['frame'])
        self.assertEqual(air.summary(g)[0][-1],g.percent(goal))
        self.assertEqual(recon.summary(g)[0][1],g.percent(goal))
        self.assertEqual(recon.summary()[0][1],goal)
        self.assertEqual(air.summary()[0][-1],goal)


class FieldOrders(TestCase):
    def setUp(self):
        self.field=FieldCommand(GRID)
        self.bot=BotPlayer()
        self.p=Priority(GRID)
        self.memory=MissionMemory()
        self.s=seat()
        self.s['_map']=dict(bounds=asdict(GRID),sites={})
        self.side=[100,143]

    def step(self,goal=None,report=None):
        self.s['frame']+=56
        self.p.publish(self.s)
        self.field.observe(self.s,self.p,report)
        actions=[] if not goal else [dict(op='attack_move',units=list(range(20,30)),cell=GRID.percent(goal))]
        actions=self.field.plan.steer(self.s,self.bot,actions,self.field.protected)
        orders,errors,marks=self.bot.compile(self.s,self.s,actions)
        self.assertFalse(errors)
        orders,marks=self.field.screen(self.s,orders,marks,self.bot)
        extra=self.field.advance(self.s,self.p,self.bot,None,self.memory,orders,marks)
        return orders+extra,marks

    def test_remote_intent_reaches_formed_force_and_does_not_flip_in_combat(self):
        wave(self.s,50)
        self.s['objects'].append(obj(6,'NAWEAP',3,self.side,side=2))
        orders,_=self.step(self.side)
        self.assertTrue(orders)
        self.assertGreater(len(self.field.wave.members),10)
        self.assertEqual(self.field.wave.target['id'],6)
        self.assertIsNone(self.field.requested_area)
        self.step(GOAL)
        self.assertEqual(self.field.wave.target['id'],6)

    def test_blind_destination_gets_one_scout_without_a_fake_target(self):
        wave(self.s,10)
        self.s['objects']=[u for u in self.s['objects'] if u['side']==0]
        self.s['objects'].append(obj(50,'YDOG'))
        orders,marks=self.step(self.side)
        self.assertEqual([orders[i] for i in marks],[dict(op='move',units=[50],cell=self.side)])
        self.assertFalse(self.field.wave.members)
        self.assertEqual(self.s['forces']['战术指定区'][0],GRID.percent(self.side))
        self.p.receive(1,'全军撤退',self.s)
        self.step()
        self.assertIsNone(self.field.requested_area)

    def test_side_search_continues_while_main_force_sights_a_base(self):
        wave(self.s,50)
        self.s['objects'].append(obj(91,'YDOG'))
        self.s['survey'].update(stride=8,explored=[[100,122]],unknown=[[100,130]])
        orders,marks=self.step()
        self.assertTrue(self.field.wave.members)
        self.assertEqual([orders[i] for i in marks],[dict(op='move',units=[91],cell=[100,130])])
        self.assertNotIn(91,self.field.wave.members)
