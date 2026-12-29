"""Synthetic local-seat snapshots. No game, model, database or file writes."""
import io
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from base_readiness import Situation,SectorGuard
from battle_strategy import notes,review_messages,review_choices
from check_battles import read_run
from field_command import FieldCommand
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from test_force_plan import snow, obj, HOME, GRID

ALERT='受压_区域设施来向敌兵估计可应对火力'


def flanks():
    s=snow()
    s['objects']+=[obj(101,'ZEP',1,[112,90],side=2),obj(102,'ZEP',1,[111,90],side=2),
                   obj(103,'HTNK',1,[88,90],side=2)]
    s['objects']+=[obj(200+i,'HARP',0,HOME) for i in range(5)]
    s['objects']+=[obj(300+i,'LTNK',1,HOME) for i in range(5)]
    terrain=[[x,90,0,4,0,0,0,1,1,0,1] for x in [93,96,104,108]]
    s['survey']=dict(terrain=terrain,explored=[r[:2] for r in terrain])
    return s


class BaseReadiness(TestCase):
    def setUp(self):
        self.s=snow()
        self.f=FieldCommand(GRID)
        self.p=Priority(GRID)
        self.guard=SectorGuard()

    def assess(self):
        self.p.publish(self.s)
        self.f.observe(self.s,self.p)
        return notes(self.s,self.f,self.p.book,GRID)

    def test_unknown_empty_arriving_loaded_tanks_are_distinct(self):
        self.s['objects']+=[
            obj(10,'NATBNK',3,HOME,PassengerCount=0),obj(11,'NATBNKK',3,HOME,bunker_open=True,bunker_occupant=0),
            obj(12,'NATBNK',3,HOME,bunker_open=False,bunker_occupant=0),
            obj(13,'NATBNK',3,HOME,bunker_open=False,bunker_occupant=21),
            obj(21,'LTNK',1,HOME,bunker_id=13),obj(22,'HTNK',1,[107,90],side=2)]
        data=self.assess()['战场实力']
        self.assertEqual(data['基地态势']['坦克堡'],{'空':1,'未知':1,'已驻':1,'对接中':1})
        self.assertEqual(data['兵力_步车空_地防_防空_兵营车厂']['我方'][1:4],[0,0,1])
        self.assertEqual(data['基地态势'][ALERT][0][-1],1)
        self.s['objects']=[u for u in self.s['objects'] if u['id'] not in (13,21)]
        self.assertEqual(Situation(self.s).report()[ALERT][0][-1],0)

    def test_powered_down_tower_does_not_protect_refinery(self):
        self.s['objects']+=[obj(20,'YAGGUN',3,[105,90],Online=0),obj(21,'ZEP',1,[109,90],side=2)]
        self.s['objects'][1]['hp']=30
        report=Situation(self.s).report()
        self.assertIn('我矿场缺地空',report['固定火力盲区'])
        self.assertEqual(report['离线炮塔'],1)
        self.assertEqual(report['重损设施'],['我矿场'])
        self.s['objects'][2]['Online']=1
        report=Situation(self.s).report()
        self.assertNotIn('离线炮塔',report)
        self.assertNotIn('固定火力盲区',report)

    def test_three_guns_that_only_reach_one_attacker_do_not_erase_gap(self):
        self.s['objects']+=[obj(i,'YAGGUN',3,[100,90]) for i in range(15,18)]
        self.s['objects']+=[obj(20,'HTNK',1,[106,90],side=2),obj(21,'HTNK',1,[111,90],side=2)]
        report=Situation(self.s)
        self.assertEqual(report.gaps,{21})
        self.assertEqual(report.report()[ALERT][0][-2:],[2,1])

    def test_damaged_plant_and_serial_situation_reach_strategy(self):
        self.s['objects']+=[obj(70,'YAWEAP',3,HOME),obj(71,'YABRCK',3,HOME)]
        self.s.update(factories={'Infantry':{'type':'INIT','paused':True}},traffic={'拥堵点数':2})
        options=self.assess()
        self.assertEqual(options['战场实力']['基地态势']['产线状况'],{'车辆':'空闲','步兵':'暂停'})
        self.assertIn('疏导',str(options['复核重点']))

    def test_cover_each_flank_without_stealing_other_jobs(self):
        s=flanks()
        orders=[dict(op='move',units=[201],cell=[110,90])]
        self.guard.observe(s)
        out=self.guard.advance(s,{200,300},orders)
        self.assertEqual(len(out),2)
        self.assertEqual([(a['cell'],a['units']) for a in out],
                         [([108,90],[202,203,204]),([93,90],[301,302])])
        self.assertEqual(self.guard.summary(),{'我建造厂右下防空':3,'我建造厂左上反甲':2})
        self.assertNotIn(300,self.guard.reserved)
        self.assertFalse(self.guard.advance(s))
        self.guard.receipt(out,dict(statuses=['Ok','Rejected']),s['frame'])
        self.assertEqual(self.guard.reserved,{202,203,204})
        s['frame']+=48
        s['objects']=[u for u in s['objects'] if u['side']==0]
        self.guard.observe(s)
        self.assertFalse(self.guard.reserved)

    def test_disabled_or_ineligible_units_never_take_a_guard_job(self):
        s=flanks()
        s['objects']=[u for u in s['objects'] if u['id']<200]
        variants=[dict(bunker_id=17),dict(moving=1),dict(PassengerCount=1),dict(Ammo=0),
                  dict(shared=1),dict(deployed=True),dict(side=1),dict(hp=5),dict(target=101)]
        s['objects']+=[obj(i+200,'HARP',0,HOME,**kw) for i,kw in enumerate(variants)]
        self.assertFalse(self.guard.advance(s))
        s['frame']+=80
        s['locked']=True
        s['objects'].append(obj(701,'HARP',0,HOME))
        self.assertFalse(self.guard.advance(s))

    def test_no_orders_into_fog_or_water_and_no_mailbox_overflow(self):
        s=flanks()
        s['survey']['explored']=[]
        self.assertFalse(self.guard.advance(s))
        s['frame']+=50
        s['survey']=flanks()['survey']
        self.assertFalse(self.guard.advance(s,orders=[dict(op='queue',units=[])]*32))
        self.assertEqual(len(self.guard.advance(s,limit=1)),1)

    def test_ally_gets_short_range_assistance_not_a_command_to_allied_units(self):
        self.s['objects']+=[obj(2_000,'GACNST',3,[136,90],side=1),
                            obj(2_001,'HTNK',1,[144,90],side=2),
                            obj(2_002,'MARA',1,[131,90]),obj(2_003,'MARA',1,[130,90],side=1)]
        out=self.guard.advance(self.s)
        self.assertEqual(out,[dict(op='attack_move',units=[2_002],cell=[144,90])])
        self.assertTrue(next(iter(self.guard.summary())).startswith('盟'))

    def test_counter_choices_and_experience_track_current_opponent(self):
        self.s=flanks()
        opts=self.assess()
        self.assertEqual(set(opts['缺口补兵备选_资金够单批']),{'防空','反甲'})
        selected=review_choices('【主攻T1 YAHCR】',opts)
        self.assertEqual(selected['prefer'],['YAHCR'])
        context={'可比往局':[{'相同敌型':['ZEP'],'上一波':'受阻'},{'相同敌型':['DOG']}]}
        packet={'帧':2,'敌方数量':{'ZEP':1}}
        brief=json.loads(review_messages(packet,'',None,None,opts,context)[1]['content'])
        self.assertEqual(brief['可比往局_仅作假设'],context['可比往局'][:1])
        self.s['money']=100
        self.assertNotIn('缺口补兵备选_资金够单批',self.assess())

    def test_actual_army_driver_never_orders_the_same_unit_twice(self):
        self.s=flanks()
        self.assess()
        self.p.delivered.add(201)
        out=self.f.advance(self.s,self.p,BotPlayer(),None,MissionMemory(),[],[])
        ids=[i for a in out for i in a['units']]
        self.assertNotIn(201,ids)
        self.assertEqual(len(ids),len(set(ids)))
        self.assertTrue(self.f.sector.reserved)
        self.assertIn('侧翼预备队',self.s['forces'])
        self.assertFalse(self.f.sector.reserved & self.f.wave.members)


class HistoricEvidence(TestCase):
    def test_tracking_requires_membership_receipt_and_positive_displacement(self):
        order=dict(op='attack_move',units=[2,3,4],cell=[20,10])
        log={
            'combined_arms':[dict(frame=80,plan=dict(主力=dict(阶段='推进',兵力=2)),members=[2,3],orders=[order])],
            'receipts':[dict(frame=80,orders=[order],ack=dict(statuses=['Ok']))],
            'movement':[dict(frame=64,units=[[i,'MARA',[5,10]] for i in (2,3,4)]),
                        dict(frame=144,units=[[2,'MARA',[15,10]],[3,'MARA',[5,10]],[4,'MARA',[17,10]]])]}
        def source(path,*args,**kwargs):
            if path.stem not in log:
                raise FileNotFoundError
            return io.BytesIO(b'\n'.join(json.dumps(row).encode() for row in log[path.stem]))
        with patch.object(Path,'open',source):
            self.assertEqual(read_run(Path('offline'))['单波最多向前位移'],1)
            log['receipts'][0]['ack']['statuses']=['Rejected']
            self.assertEqual(read_run(Path('offline'))['单波最多向前位移'],0)
            log['receipts'][0]['orders'].append(dict(op='move',units=[2]))
            self.assertEqual(read_run(Path('offline'))['同帧多令单位次数'],1)
