"""Run the skirmish strategy-to-army interface without a server or game."""
import json
import threading
import unittest
from collections import Counter

from battle_strategy import notes, review_choices, public_report
from mission_memory import MissionMemory
from field_command import FieldCommand
from force_plan import ForcePlan
from battle_memory import Battle
from player_priority import Priority
from production import BotPlayer
from strategy_lane import StrategyLane, brief
from test_force_plan import snow, wave, obj, GRID, HOME, GOAL, order


def scenario():
    s=snow()
    wave(s,0)
    s['objects'].append(obj(6,'NAWEAP',3,(100,154),side=2))
    for j in range(40):
        unit=('MARA','DUNE','HARP','DUNE')[j%4]
        s['objects'].append(obj(20+j,unit,int(unit=='MARA')))
    field=FieldCommand(GRID)
    pri=Priority(GRID)
    pri.publish(s)
    field.observe(s,pri)
    return s,field,pri


def qty(batch):
    return Counter(a.get('product') for a in batch if a['op']=='queue')


class StrategicDirection(unittest.TestCase):
    def setUp(self):
        self.s,self.f,self.pri=scenario()
        self.p=BotPlayer()
        self.options=notes(self.s,self.f,self.pri.book,GRID)
        self.targets=self.options['目标']

    def test_bound_to_current_offers_not_reasoning_or_previous_target_numbers(self):
        select=lambda msg:review_choices(msg,self.options)
        self.assertFalse(select('对面有坦克，不能造【MARA】'))
        self.assertFalse(select('【T9 PLAG 未知兵种 高地 驻楼】不能造MARA'))
        chosen=select('【T2 TELE MIND DISK 不扩 换线】另一据点更弱。')
        self.assertEqual(chosen['target'],self.targets['T2']['id'])
        self.assertEqual(chosen['prefer'],['TELE','MIND'])
        self.assertEqual(chosen['capacity'],'hold')
        self.assertEqual(chosen['method'],'换线')
        self.assertEqual(chosen['据点'],self.targets['T2']['据点'][:2])

    def test_high_ground_cannot_silently_detour_to_another_front(self):
        self.options['高地机会']={'相邻据点':'T2','目标':['E2',[70,72]]}
        self.assertNotIn('site',review_choices('【T1 高地】',self.options))
        self.assertEqual(review_choices('【高地】',self.options)['target'],self.targets['T2']['id'])

    def test_tactical_headings_survive_the_strategy_lane(self):
        # Real review headings from frames 22136 and 48864.
        self.targets['T3']=dict(据点=['B3',[85,55]],area=dict(center=[170,100],radius=18))
        self.options['高地机会']={'相邻据点':'T3','目标':['E2',[85,55]]}
        self.options['厂房扩产可选']=['扩车','扩步']
        for heading,code,method in (('**T3 T1 稳推 顺路高地**','T3','高地'),
                                    ('T2 T1 稳推 换线','T2','换线')):
            with self.subTest(heading=heading):
                lane=StrategyLane(dict(model='local',strategy_mode='advisory'),0)
                lane.deadline=20
                lane.stop=threading.Event()
                lane.source=100
                lane.options=self.options
                lane.results.put(('ok',heading+'\n\n先压制产线。暂不 扩车 MARA。',{}))
                result=lane.tick(19,150,19)
                chosen=result['report']['决策']
                self.assertEqual(chosen['area'],self.targets[code]['area'])
                self.assertEqual(chosen['next_area'],self.targets['T1']['area'])
                self.assertEqual(chosen['maneuver'],'稳推')
                self.assertEqual(chosen['method'],method)
                self.assertEqual(chosen.get('target'),self.targets[code].get('id'))
                self.assertEqual('site' in chosen,code=='T3')
                self.assertTrue(set(chosen).isdisjoint({'capacity','prefer','expansion','special'}))

    def test_heading_requires_an_entire_first_line_and_valid_offered_fronts(self):
        self.options['厂房扩产可选']=['扩车','不扩']
        self.options['高地机会']={'相邻据点':'T2'}
        for text in ('建议 T2 T1 稳推 换线','暂不进攻\nT2 T1 稳推 换线','不要 T2 T1 稳推',
                     'T2 T1 稳推 并不合适','**T2 T1 稳推** 不执行','T2 T1 稳推 不换线',
                     'T2 T1','T2 T1 换线','T2 T1 稳推 扩车','T1 突袭 MARA','**T2 夹击',
                     'T99 T1 稳推','主攻T99 备用T1 稳推','备用T1 稳推','T1 T99 稳推',
                     'T2 T2 歼敌','T99 T2 稳推 顺路高地','T1 T2 T1 夹击'):
            with self.subTest(text=text):
                self.assertEqual(review_choices(text,self.options),{})
        selected=review_choices('主攻T1 夹击 顺路高地\r\n扩车',self.options)
        self.assertEqual(selected['area'],self.targets['T1']['area'])
        self.assertTrue(set(selected).isdisjoint({'site','method','capacity','next_area'}))
        self.assertFalse(review_choices('T2 T1 稳推 换线',dict(self.options,_controlled=True)))
        for tag in ('【T99 T2 稳推 高地 不扩】','[无主攻 T2 顺路高地 不扩]'):
            self.assertEqual(review_choices(tag,self.options),{'capacity':'hold'})

    def test_areas_selected_in_order_and_options_never_invented(self):
        choice=review_choices('【主攻T2 备用T1 夹击 铁幕车 矿1 扩步】',self.options)
        self.assertEqual(choice['area'],self.targets['T2']['area'])
        self.assertEqual(choice['next_area'],self.targets['T1']['area'])
        self.assertEqual(choice['maneuver'],'夹击')
        self.assertTrue(set(choice).isdisjoint({'special','expansion','capacity'}))
        view=public_report(dict(决策=choice))
        self.assertNotIn('center',json.dumps(view))
        self.assertIn('备选战区',view['决策'])

    def test_real_field_does_not_release_a_target_to_a_new_seal_team(self):
        s=snow()
        wave(s,48)
        next(u for u in s['objects'] if u['id']==5)['type']='NAWEAP'
        pri=Priority(GRID)
        field=FieldCommand(GRID)
        def step():
            pri.publish(s)
            field.observe(s,pri)
            return field.advance(s,pri,self.p,None,MissionMemory(),[],[])
        step()
        self.assertEqual(field.wave.target['id'],5)
        s['frame']+=80
        s['objects'].extend([obj(400,'GHOST'),obj(401,'GHOST')])
        step()
        self.assertNotIn(5,field.special.targets)
        self.assertEqual(field.wave.target['id'],5)
        self.assertNotEqual(field.wave.phase,'回撤')

    def test_full_field_with_no_building_detaches_escorts_while_army_marches(self):
        s=snow()
        wave(s,154)
        s['objects']=[o for o in s['objects'] if o['side']!=2]
        s['objects'].extend(obj(i,'HTNK',1,GOAL,side=2,owner=6) for i in range(500,516))
        s['objects']+=[obj(300,'YENGINEER'),obj(301,'CAEXPS',3,(123,90),side=3)]
        field=FieldCommand(GRID)
        pri=Priority(GRID)
        pri.publish(s)
        field.observe(s,pri)
        facts=notes(s,field,pri.book,GRID)
        chosen=review_choices('【T1 歼敌 夺点】',facts)
        self.assertEqual(chosen['area']['owner'],6)
        self.assertNotIn('target',chosen)
        field.observe(s,pri,dict(版本=3,决策=chosen))
        batch=field.advance(s,pri,self.p,None,MissionMemory(),[],[])
        self.assertTrue(batch)
        self.assertGreaterEqual(len(field.wave.members),100)
        self.assertEqual(len(field.special.reserved),3)
        self.assertFalse(field.special.reserved & field.wave.members)
        self.assertEqual(field.wave.target['kind'],1)
        ids=[i for a in batch for i in a['units']]
        self.assertEqual(len(set(ids)),len(ids))
        self.assertLessEqual(len(batch),32)
        self.assertEqual(field.screen(s,[dict(op='stop',units=[300])],[],self.p)[0],[])

    def test_orders_real_lot_instead_of_shadow_bonus_receipts_stop_repeats(self):
        self.s['_doctrine']=dict(version=1,prefer=['TELE','YURIPR'],regroup=True)
        plan=self.f.plan
        plan.observe(self.s)
        plan.steer(self.s,self.p,[order('DUNE'),order('MARA')])
        batch=plan.reinforce(self.s,self.p)
        self.assertEqual(qty(batch),dict(TELE=5,YURIPR=5))
        plan.receipt(batch,dict(statuses=['Ok' if a['product']=='YURIPR' else 'Rejected' for a in batch]))
        self.s['frame']+=100
        plan.observe(self.s)
        self.assertEqual(plan.report({})['战略补兵已获回执'],['YURIPR'])
        retry=plan.reinforce(self.s,self.p)
        self.assertEqual(qty(retry),dict(TELE=5))
        plan.receipt(retry,dict(statuses=['Ok']*len(retry)))
        self.s['frame']+=100
        plan.observe(self.s)
        self.assertFalse(plan.reinforce(self.s,self.p))

    def test_active_threat_breaks_regroup_and_preserves_player_lane(self):
        self.s['_doctrine']=dict(version=1,regroup=True)
        self.s['objects'].extend(obj(200+i,'ZEP',1,HOME,side=2) for i in range(38))
        plan=self.f.plan
        plan.observe(self.s)
        self.assertTrue(plan.emergency)
        self.assertEqual(qty(plan.reinforce(self.s,self.p,{'Infantry'})),dict(YAHCR=5))

    def test_same_armies_change_vehicle_order_when_objective_changes(self):
        # Global totals, cash and tech are identical. Only the reviewed
        # objective changes between the two decisions.
        s=self.s
        s['objects'].extend(obj(100+i,'HTNK',1,GOAL,side=2) for i in range(30))
        s['objects'].extend(obj(200+i,'ZEP',1,(100,154),side=2) for i in range(30))
        chosen=[]
        for target in (5,6):
            plan=ForcePlan()
            s['_doctrine']=dict(version=1,target=target)
            plan.observe(s)
            chosen.append(qty(plan.reinforce(s,self.p,{'Infantry'})))
        self.assertEqual(chosen,[dict(TELE=5),dict(YAHCR=5)])

    def test_funds_and_order_ownership_overrule_a_review(self):
        self.s['_doctrine']=dict(version=1,prefer=['TELE','YURIPR'],regroup=True)
        plan=self.f.plan
        plan.observe(self.s)
        self.assertFalse(plan.reinforce(self.s,self.p,{'Vehicle','Infantry'}))
        self.assertFalse(plan.reinforce(dict(self.s,money=400),self.p))
        self.assertFalse(plan.reinforce(dict(self.s,_player_reserve=1),self.p))

    def test_roads_reopen_and_next_wave_can_replenish(self):
        plan=self.f.plan
        self.s['objects'].extend(obj(80+i,'DUNE') for i in range(100))
        self.s['traffic']={'拥堵点数':12}
        self.s['_doctrine']=dict(version=1,prefer=['DUNE'])
        plan.observe(self.s)
        self.assertFalse(plan.reinforce(self.s,self.p))
        self.s.update(traffic={},_doctrine={},frame=600)
        plan.observe(self.s)
        self.assertTrue(plan.reinforce(self.s,self.p))

    def test_escorts_do_not_pass_for_siege_or_front_line(self):
        self.s['objects'].extend(obj(80+i,t,1) for i,t in enumerate(('TELE','DISK','DISK')))
        self.f.wave.advance(self.s,self.pri.book)
        self.assertTrue({80,81,82}<=self.f.wave.members)
        self.assertTrue(all(self.f.wave.jobs[i]=='control' for i in (80,81,82)))
        self.assertEqual(self.f.wave.summary()['分工']['磁控与飞碟'],3)

    def test_same_site_reaches_field_and_strategic_prompt_over_multiple_reviews(self):
        s,f=self.s,self.f
        w=f.wave
        for _ in range(3):
            s['_doctrine']=dict(target=6)
            w.advance(s,self.pri.book)
            self.assertTrue(w.members)
            self.assertEqual(w.target['id'],6)
            w.reason='兵力损失过大'
            w._review()
            w._end()
            s['frame']+=16000
        f.publish(s,self.pri)
        options=notes(s,f,self.pri.book,GRID)
        msgs=brief({'帧':s['frame'],'_battle_options':options},'',None)
        fact=json.loads(msgs[-1]['content'])
        self.assertEqual(len(fact['上波结果']),3)
        self.assertEqual(fact['本局攻势受挫'],s['forces']['本局攻势受挫'])
        self.assertEqual(fact['本局攻势受挫'][0]['受挫'],3)
        w.advance(s,self.pri.book)
        self.assertEqual(w.target['id'],5)

    def test_steer_to_actual_front_and_remember_stalled_waypoint(self):
        s,f=self.s,self.f
        w=f.wave
        s['_doctrine']=dict(target=6)
        w.advance(s,self.pri.book)
        self.assertEqual(w.target['id'],6)
        w.reason='队形分散或推进受阻'
        w._review()
        w._end()
        s['frame']+=240
        f.publish(s,self.pri)
        options=notes(s,f,self.pri.book,GRID)
        msgs=brief({'帧':s['frame'],'_battle_options':options},'',None)
        fact=json.loads(msgs[-1]['content'])
        self.assertIn('末段位置',fact['上波结果'][-1])
        self.assertIn('近期受阻',next(v['据点'] for v in options['目标'].values() if v['id']==6))
        w.advance(s,self.pri.book)
        self.assertEqual(w.target['id'],5)
        self.assertIn(w.lessons[-1]['point'],w.avoid)


class ReviewScheduling(unittest.TestCase):
    def setUp(self):
        self.lane=StrategyLane(dict(model='local',strategy_mode='advisory'),0)

    def finish(self,outcome,now=20,alert=False):
        lane=self.lane
        lane.short_cycle=True
        lane.deadline=20
        lane.stop=threading.Event()
        lane.source=100
        lane.results.put((outcome,'【不扩】先整队。',{}))
        lane.options={'目标':{}}
        return lane.tick(now,150,19,alert=alert)['state']

    def test_three_failures_do_not_disable_the_rest_of_the_match(self):
        lane=self.lane
        for failure in ['deadline','incomplete','incomplete']:
            self.assertEqual(self.finish(failure),failure)
            self.assertTrue(lane.enabled and lane.text_only)
            self.assertFalse(lane.report)
        self.assertEqual(self.finish('ok',20.12),'ok')
        self.assertEqual(lane.report['决策']['capacity'],'hold')
        wire={}
        lane.attach(wire)
        self.assertEqual(wire['战略参考']['版本'],1)
        lane.tick(141,400,144)
        self.assertFalse(lane.report)

    def test_preemption_and_late_poll_never_commit_a_stale_choice(self):
        self.assertEqual(self.finish('ok',19,alert=True),'stale')
        self.assertEqual(self.finish('ok',20.5),'stale')
        self.assertIsNone(self.lane.report)

    def test_temporary_vision_decay_does_not_suppress_reviews(self):
        b=Battle()
        s=dict(frame=33982,power=[2000,1200])
        seen=[obj(150050,'YAVISN',3),obj(2334,'YACNST',3)]
        damage=dict(frame=s['frame'],kind='damage',unit=150050,other=None,value=3)
        self.assertFalse(b.sample(s,seen,[damage])[1])
        self.assertFalse(b.hits)
        self.assertFalse(b.sample(s,seen,[dict(damage,other=45,value=55)])[1])
        self.assertEqual(len(b.hits),1)
        self.assertTrue(b.sample(s,seen,[dict(damage,unit=2334)])[1])

    def test_overdue_review_may_run_during_skirmish_but_base_and_chat_preempt(self):
        lane=self.lane
        self.assertTrue(lane.review_blocked(5,False,False,4))
        self.assertFalse(lane.review_blocked(85,False,False,4))
        self.assertTrue(lane.review_blocked(86,False,True,1))
        self.assertTrue(lane.review_blocked(87,False,False,9))
        self.assertTrue(lane.review_blocked(88,True,False,0))
