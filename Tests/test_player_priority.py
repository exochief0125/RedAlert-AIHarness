"""Player text, revision, production and withdrawal tests on seat-local observations."""
from types import SimpleNamespace
from unittest import TestCase

from battle_map import Grid
from player_intent import parse
from player_priority import Priority, PATHS
from production import BotPlayer


class Commands(TestCase):
    def setUp(self):
        self.grid=Grid(126,4,3,118,110)
        self.pri=Priority(self.grid)
        self.player=BotPlayer()
        self.s=dict(frame=24,session='p',house=1,seat='ally',money=9000,
                    bot=dict(active=True,slot=2,human_house=0,domains=15),
                    objects=[],factories={},buildable=[dict(type=t,lane=line,cost=300)
                    for t,line in [('YTNK','Vehicle'),('PCV','Vehicle'),('DUNE','Infantry')]])

    def step(self,frames=8):
        self.s['frame']+=frames
        return self.pri.advance(self.s,self.player)

    def tell(self,text,mid=1):
        self.pri.receive(mid,text,self.s)

    def test_direct_and_late_messages(self):
        for t in ('拉基地到中间发展','出个基地，然后拉中展开，扩张','你能先造基地车到中间吗？',
                  '你把基地车拉到地图正中间','去中央开分矿','在中部建个分基地','别造坦克，先出基地车到中间'):
            with self.subTest(t=t):
                self.assertEqual(parse(t,self.s).target,(50,50))
        self.tell('出个基地，然后拉中展开，扩张')
        self.tell('出基地，优先！',2)
        self.tell('全他妈给我取消了。给我先造基地车',4)
        self.tell('开始造了没有？',6)
        self.tell('不造基地了？',8)
        self.tell('取消其他的啊',10)
        self.tell('立即执行啊！',11)
        self.assertEqual(self.pri.mid,10)
        self.assertTrue(self.pri.clear)
        self.assertEqual(self.pri.req.target,(50,50))
        self.tell('改成去左下',12)
        self.tell('改到右上',9)
        self.assertEqual(self.pri.req.target,(20,80))
        self.tell('改到坐标[64,30]',13)
        self.assertEqual(self.pri.req.target,(64,30))

    def test_no_clear_on_questions_quotes_negations_or_unrelated_units(self):
        self.tell('拉基地到中间发展')
        for text in ('是否开始造基地车','你没造基地车吗？','不造基地了？','你上次不是说全取消',
                     '我没让你全部取消','不要把队列都取消','别全取消','别把所有兵都取消',
                     '别把基地车拉到左边','不要撤销基地车','不要取消其他的','“全取消”',
                     '如果你造基地车','把部队拉出基地在中间集结','让步兵从基地去中间'):
            with self.subTest(text=text):
                self.assertIsNone(parse(text,self.s,self.pri.req))
        self.assertIsNone(parse('取消其他的啊',self.s))

    def test_withdraw_only_our_product_and_wait_for_confirmation(self):
        for t in ('取消任务','撤销','停止生产基地车','取消造基地车','算了','别造了','先不造基地了'):
            with self.subTest(t=t):
                self.pri=Priority(self.grid)
                self.tell('先造基地车')
                self.s.update(factories={'Vehicle':dict(type='PCV',ready=0,queued=2)},
                              commitments=[dict(head='PCV',tail=[['YTNK',500]])])
                self.tell(t,2)
                self.assertEqual(self.step(),[dict(op='cancel',units=[],product='PCV')])
                self.assertTrue(self.pri.active)
                self.s['factories']['Vehicle']=dict(type='YTNK',ready=0,queued=1)
                self.assertFalse(self.step())
                self.assertFalse(self.pri.active)

    def test_never_auto_deploy_if_requested_move_only(self):
        self.tell('把基地车拉中间先不要展开')
        self.assertFalse(self.pri.route.deploy)

    def test_every_faction_uses_real_offer_not_decoy(self):
        for yard,(car,*_) in PATHS.items():
            with self.subTest(yard=yard):
                self.s['objects']=[dict(id=1,type=yard,kind=3,side=0,hp=300)]
                self.s['buildable']=[dict(type='XPCV',lane='Vehicle'),dict(type=car,lane='Vehicle')]
                self.pri=Priority(self.grid)
                self.tell('造个基地车')
                self.assertEqual(self.step(),[dict(op='queue',units=[],product=car)])

    def test_radar_lost_while_rebuilding_factory(self):
        self.s['objects']=[dict(id=i,type=t,kind=3,side=0,hp=300) for i,t in
                           enumerate(['YACNST','YAPOWR','YARIREFN'])]
        self.tell('拉基地到中间发展')
        for i,t in enumerate(['YAWEAP','YAPSIS','PCV'],10):
            self.s['buildable']=[dict(type=t,lane='Vehicle' if t=='PCV' else 'Building')]
            self.assertEqual(self.step()[0]['product'],t)
            self.s['objects'].append(dict(id=i,type=t,kind=3,side=0,hp=400))
        self.assertEqual(self.pri.locked,{'Vehicle'})

    def test_control_both_visible_and_unsent_orders_and_preserve_completed_head(self):
        self.tell('全部取消，先造基地车')
        self.s['factories']=dict(Building=dict(type='YAPOWR',ready=1,queued=1),
                                  Vehicle=dict(type='YTNK',ready=0,queued=3),
                                  Infantry=dict(type='DUNE',ready=0,queued=1))
        self.player.tail={'Vehicle':[('YTNK',30)],'Infantry':[('DUNE',5)]}
        self.player.staged=self.player.tail.copy()
        # Missing ledger: act on the known heads once and re-read.
        self.assertEqual([a['product'] for a in self.step()],['YTNK','DUNE'])
        self.assertFalse(self.player.staged or self.player.tail)
        self.assertIn('Building',self.player.placement.plans)
        self.s['factories'].pop('Vehicle')
        self.s['factories'].pop('Infantry')
        self.assertEqual([a['product'] for a in self.step()],['PCV'])

    def test_named_squad_counts_delivered_even_after_loss(self):
        self.tell('先造七个沙丘骑兵')
        self.assertEqual(self.pri.req.count,7)
        self.assertEqual(len(self.step()),5)
        def unit(uid):
            return dict(type='DUNE',kind=0,id=uid,side=0,hp=200)
        self.s['objects']=[unit(1),unit(2),unit(3)]
        self.s['factories']={'Infantry':dict(type='DUNE',queued=2,progress=13)}
        self.assertFalse(self.step())
        self.s['objects']=[unit(3),unit(4),unit(5)]
        self.s['factories']={}
        self.assertEqual(len(self.step(64)),2)
        self.s['objects']=[unit(6),unit(7)]
        self.assertFalse(self.step(64))
        self.assertFalse(self.pri.active)

    def test_nicknames_require_a_unique_live_offer_and_an_actual_order(self):
        for text in ('出基洛夫啊','出辐射兵'):
            self.assertIsNone(parse(text,self.s))
        self.s['buildable'] += [dict(type=t,lane=k,cost=950) for t,k in
                                [('ZEP','Vehicle'),('DESO','Infantry'),('APOC','Vehicle')]]
        for text,t,count in [('出基洛夫啊','ZEP',5),('来两架基洛夫飞艇','ZEP',2),('先出 Kirov','ZEP',5),
                             ('出十个辐射兵','DESO',10),('帮我出辐射工兵','DESO',5),('造灾厄','APOC',5)]:
            with self.subTest(text=text):
                r=parse(text,self.s)
                self.assertEqual((r.product,r.count),(t,count))
        for text in ('你能出基洛夫吗','对面出基洛夫了','我出辐射兵','有没出辐射兵','不出辐射兵',
                     '派出基洛夫去炸车厂','别出基洛夫','为什么不出辐射兵','假如你出辐射兵','能出基洛夫'):
            with self.subTest(text=text):
                self.assertIsNone(parse(text,self.s))
        self.pri.latest_text='请给我整一批辐射兵'
        self.assertTrue(self.pri.semantic('优先生产辐射工兵',self.s))
        self.assertFalse(self.pri.semantic('优先生产基洛夫飞艇',self.s))
        self.s['buildable'].append(dict(type='DESOR',lane='Infantry',cost=1000))
        self.assertIsNone(parse('出辐射兵',self.s))
        self.assertFalse(self.pri.semantic('优先生产辐射工兵',self.s))
        self.s['buildable']=[a for a in self.s['buildable'] if a['type']!='DESO']
        self.assertEqual(parse('出辐射兵',self.s).product,'DESOR')

    def test_nickname_cancels_only_the_requested_product_even_after_tech_loss(self):
        self.s['buildable'].append(dict(type='DESO',lane='Infantry',cost=950))
        self.tell('出辐射兵')
        self.assertEqual(self.pri.locked,{'Infantry'})
        self.s.update(buildable=[],factories={'Infantry':dict(type='DESO',ready=0,queued=2),
                                              'Vehicle':dict(type='YTNK',ready=0,queued=1)},
                      commitments=[dict(head='DESO',tail=[['DUNE',300]])])
        self.tell('取消辐射兵',2)
        self.assertEqual(self.step(),[dict(op='cancel',units=[],product='DESO')])

    def test_semantic_handoff_grounded_and_never_escalates_to_cancel_all(self):
        self.pri.latest_text='给我整一辆基地车'
        self.assertFalse(self.pri.semantic('优先生产加特林坦克',self.s))
        self.assertFalse(self.pri.semantic('优先生产基地车，其他全部取消',self.s))
        self.assertFalse(self.pri.semantic('优先生产基地车拉到左下',self.s))
        self.pri.latest_text='你有基地车吗？'
        self.assertFalse(self.pri.semantic('优先生产基地车',self.s))
        db=SimpleNamespace(rows=lambda sid,after:[(1,'玩家','给我整一辆基地车'),(2,'AI','好')],
                           agreements=lambda sid:[(1,24,'优先生产厄普西隆机动建设车')])
        self.pri.poll(SimpleNamespace(sid='demo',db=db),self.s)
        self.assertEqual(self.step(),[dict(op='queue',units=[],product='PCV')])

    def test_preemptive_faction_and_session_limits(self):
        self.tell('优先造基地车')
        for bot in (dict(active=False),dict(slot=1),dict(human_house=1),dict(domains=0)):
            old=self.s['bot']
            self.s['bot']=dict(old,**bot)
            self.assertFalse(self.step())
            self.s['bot']=old
        self.assertEqual(len(self.step()),1)

    def test_cash_shortage_preserves_income_and_pauses_discretionary_batches(self):
        self.tell('造基地车')
        self.s['money']=180
        self.s['factories']={'Vehicle':dict(type='PCV',queued=1,progress=15)}
        self.s['commitments']=[dict(head='PCV',balance=265,tail=[])]
        self.s['buildable'].append(dict(type='YAPOWR',lane='Building',cost=600))
        self.player.session='p'
        self.player.tail={'Infantry':[('DUNE',10)]}
        self.assertFalse(self.step())
        actions=[dict(op='queue',product=t) for t in ('YAPOWR','DUNE')]
        self.assertEqual(self.pri.protect(self.s,self.s,self.player,actions)[0],actions[:1])
        self.assertEqual(self.player.advance(self.s),[])
        self.assertEqual(self.player.tail['Infantry'],[('DUNE',10)])
        self.s['money']=6000
        self.assertFalse(self.step())
        self.assertEqual(len(self.player.advance(self.s)),5)
