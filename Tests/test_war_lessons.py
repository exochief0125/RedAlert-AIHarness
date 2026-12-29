"""Verify persistence against a disposable database. Never start the game or a model."""
import json
from contextlib import closing
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from battle_memory import Battle
from chat_store import Store
from session_context import Session
from strategy_lane import StrategyLane
from team_archive import Library, facts, identity, rows
from war_lessons import archive, choose, relevant


class CampaignAudit(unittest.TestCase):
    def test_first_sight_counts_observations_and_remembers_scouting_only_while_relevant(self):
        from war_lessons import Campaign, scout_note, experience
        audit=Campaign()
        p={'混编与出击':{'公开出生候选_尚未探明':[[1,2]],'主力':{'阶段':'推进'}}}
        for f in range(6):
            audit.observe(f,p)
            audit.observe(f,p)
        audit.observe(7000,dict(p,已发现敌基地=[dict(type='NAWEAP',hp=20)]))
        audit.observe(8000,p)
        stats=dict(执行对照=dict(audit.counts),战役复盘={'资金倍率':10})
        g=dict(stats=stats,day='20261229-131400',mapkey='a',country='China',result='败')
        self.assertIn('6次推进',scout_note(stats)[0])
        self.assertIn('F7000',scout_note(stats)[0])
        reminders=lambda: ''.join(experience([g],'a','France',10,p))
        self.assertIn('绕侧',reminders())
        p.update(帧=6000,敌方数量={'NAWEAP':1})
        self.assertNotIn('绕侧',reminders())

    def test_tracks_initial_drift_even_when_another_country_later_locks_on(self):
        from war_lessons import Campaign, campaign_note, experience
        audit=Campaign()
        for f in range(36):
            point={'目标':['NAWEAP' if f>=15 else 'E2'],'作战区':['敌1机动群' if f<15 else '生产区']}
            p={'资金':67000,'我方数量':{'GAWEAP':2},'工厂和可放位置':{'Vehicle':{'queued':6}},
               '已发现敌基地':[dict(type='NAWEAP',hp=900)],'混编与出击':{'主力':dict(point,阶段='攻坚')}}
            audit.observe(f,p)
            audit.observe(f,p)
        stats=dict(执行对照=dict(audit.counts),战役复盘={'资金倍率':10})
        g=dict(stats=stats,day='20261229-131400',mapkey='a',country='China',result='胜')
        self.assertIn('之后16次有16次瞄准产线',campaign_note(stats)[0])
        self.assertEqual(audit.counts['其中至多两座车厂'],36)
        p.update(帧=31000,敌方数量={'NAWEAP':1})
        p['当前生产队列']=p.pop('工厂和可放位置')
        report=experience([g],'a','France',10,p)
        self.assertTrue(any('机动区' in line and '异阵营' in line for line in report))
        self.assertTrue(any('车辆排队' in line for line in report))
        self.assertFalse(experience([g],'c','France',1,p))


def snapshot():
    state=dict(session='test',house=1,frame=600,money=1200,power=[500,500],
               objects=[dict(id=71,type='HTNK',side=2,cell=[20,20]),
                        dict(id=72,type='APOC',side=2,cell=[20,21]),
                        dict(id=74,type='NAWEAP',side=1,cell=[20,24]),
                        dict(id=75,type='SHK',side=2,cell=[95,98])])
    front=SimpleNamespace(area={'center':[20,20]},line=None,wings={2:1},pivot=(20,21))
    wave=SimpleNamespace(phase='集结',types={1:'LTNK',2:'DUNE',3:'LTNK'},members={1,2,3},
                         lessons=[],front=front)
    return state,wave


def finish(s,w,reason='目标已失效'):
    s.update(frame=850,money=0,power=[450,500],objects=[])
    w.phase='回撤'
    w.members={1}
    w.lessons=[dict(frame=850,summary={'原因':reason,'出发与剩余':[3,1]})]
    return [dict(kind='killed',unit=v,other=k,frame=817)
            for v,k in ((2,71),(71,1),(71,1),(72,33),(74,1),(111,1))]


def review():
    s,w=snapshot()
    b=Battle()
    b.wave(s,w,[])
    return b.wave(s,w,finish(s,w))


def request_preview(session,packet):
    """Capture exactly what StrategyLane would hand to its worker. No generation."""
    cfg=dict(model='offline',strategy_mode='advisory',_memory=session)
    lane=StrategyLane(cfg,0)
    with patch('strategy_lane.threading.Thread') as thread:
        ok=lane.offer(cfg,dict(packet,_battle_options={'目标':{}}),'',20,40)
        if not ok:
            raise RuntimeError('strategy request unavailable')
        messages=thread.call_args.kwargs['args'][1]
        return json.loads(messages[-1]['content']).get('可比往局_仅作假设',[])


class SortieTests(unittest.TestCase):
    def test_kills_are_attributed_only_to_visible_hostile_and_roster(self):
        row=review()
        self.assertEqual(row['确认损失'],1)
        self.assertEqual(row['剩余'],1)
        self.assertEqual(row['确认击毁'],1)
        self.assertEqual(row['损失型号'],{'DUNE':1})
        self.assertEqual(row['击毁型号'],{'HTNK':1})
        self.assertEqual(row['战区可见峰值'],{'HTNK':1,'APOC':1})
        self.assertIn('两翼夹击',row['战法'])
        self.assertTrue(row['曾断资'] and row['曾缺电'])
        self.assertEqual(row['出发和撤回资金'],[1200,0])
        for k in ('cell','units','target','id','owner'):
            self.assertNotIn(k,json.dumps(row))

    def test_admission_or_loss_of_contact_is_not_a_kill(self):
        s,w=snapshot()
        b=Battle()
        b.wave(s,w,[])
        finish(s,w)
        out=b.wave(s,w,[dict(kind='commanded',unit=71,other=1)])
        self.assertEqual(out['确认损失'],0)
        self.assertNotIn('确认击毁',out)
        self.assertIsNone(b.wave(s,w,[]))

    def test_pressure_needs_two_visible_samples_and_does_not_imply_kill(self):
        s,w=snapshot()
        b=Battle()
        s['objects'][0]['hp']=300
        s['objects'][1]['hp']=300
        s['objects'].append(dict(id=1,side=0,TargetInRange=1,target=71))
        b.wave(s,w,[])
        s['frame']+=8
        s['objects'][0]['hp']=240
        s['objects'][1]['hp']=100
        b.wave(s,w,[])
        finish(s,w)
        out=b.wave(s,w,[])
        self.assertEqual(out['锁定期间可见掉血目标'],{'HTNK':1})
        self.assertNotIn('确认击毁',out)

    def test_player_takeover_and_rewind_abort_unfinished_samples(self):
        for event in ('control','rewind','seat'):
            s,w=snapshot()
            b=Battle()
            b.wave(s,w,[])
            if event=='control':
                w.members.clear()
                w.phase=''
                b.wave(s,w,[])
            changes=finish(s,w)
            if event=='rewind':
                s['frame']=200
                w.lessons[-1]['frame']=200
            if event=='seat':
                s['house']=2
            self.assertIsNone(b.wave(s,w,changes))

    def test_last_fighter_dies_with_empty_phase(self):
        s,w=snapshot()
        b=Battle()
        b.wave(s,w,[])
        finish(s,w,'编队已不在场')
        w.phase=''
        w.members.clear()
        w.lessons[-1]['summary']['出发与剩余'][1]=0
        out=b.wave(s,w,[dict(kind='killed',unit=i,other=71,frame=811) for i in w.types])
        self.assertEqual(out['确认损失'],3)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.old=self.root/'runs'/'team-20261201-120000'
        self.curr=self.old.with_name('team-20261201-180000')
        for path in (self.old,self.curr):
            path.mkdir(parents=True)
            (path/'money-factor.txt').write_text('10')
            (path/'spawnmap.ini').write_text('[Map]')
            (path/'spawn.ini').write_text('[HouseCountries]\nMulti2=6\n[HouseHandicaps]\nMulti2=1')
        self.wire={'即时':dict(敌方数量={'HTNK':12,'APOC':1},我方数量={'LTNK':1})}
        (self.old/'mission.json').write_text('{"name":"Snow"}')
        (self.old/'spawn_result.json').write_text('{"result":"won"}')
        self.log('observations',[dict(frame=1,session='test',packet=dict(资金=0,电力产耗=[3,5]))])
        self.log('wave_reviews',[review(),review()])
        self.lib=Library(self.root)
        self.addCleanup(self.lib.close)
        fake=patch('settings_mo.read',return_value={'cross':True})
        fake.start()
        self.addCleanup(fake.stop)

    def log(self,name,rows):
        (self.old/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in rows))

    def get(self):
        return self.lib.lessons(*identity(self.curr),self.curr,self.wire)

    def test_quit_has_a_verifiable_case_before_an_enemy_is_seen(self):
        (self.old/'spawn_result.json').write_text('{"result":"quit"}')
        self.log('wave_reviews',[dict(review(),同区累计受挫=3,出发远炮=0)])
        self.log('events',[
            dict(frame=10,kind='queue_result',product='APOC',value='已进入生产'),
            dict(frame=30,kind='place_result',product='GAWEAP',value='已落地',completed=True),
            dict(frame=40,kind='place_result',product='FAKE',value='已落地',completed=False),
            dict(frame=41,kind='deploy_result',product='IGNORE',value='未确认完成')])
        self.log('receipts',[dict(seq=11,orders=[dict(op='attack',target=8888),
            dict(op='place',product='BADBUILD')],ack=dict(statuses=['Ok','Ok']))])
        self.assertTrue(self.lib.import_run(self.old))
        record=json.loads(self.lib.games()[0]['facts'])
        lesson=record['赛后经验']
        self.assertIn('胜负未知',lesson['整局结果'])
        self.assertIn('两翼夹击',lesson['本局打法'])
        self.assertIn('确认击毁至少1',lesson['局部成效'])
        self.assertIn('F850',lesson['交战样本'])
        self.assertIn('受挫3次',lesson['交战样本'])
        self.assertIn('远程攻坚',lesson['下局尝试'])
        self.assertEqual(record['目标结果']['已落地'],{'GAWEAP':1})
        self.assertNotIn('BADBUILD',str(lesson))
        self.assertNotIn('8888',str(lesson))
        self.assertFalse(self.lib.experience(*identity(self.curr)))
        tips=self.lib.experience(self.curr,{'即时':{'帧':1}})
        self.assertIn('退出',tips[0])
        self.assertIn('再见',tips[0])
        self.assertIn('远程攻坚',tips[0])
        self.assertEqual(self.lib.recall('上次复盘')['往局']['赛后经验'],lesson)
        outputs=[]
        def model(cfg,payload,role,budget,metrics):
            outputs.append(json.loads(payload))
            return '{"建议":"遇到同一据点反复受挫时换线。","依据":["战役复盘"]}'
        self.lib.analyze(self.old.name,{},model)
        self.lib.analyze(self.old.name,{},model)
        self.assertEqual(len(outputs),1)
        self.assertIn('目标结果',outputs[0]['统计'])
        self.assertNotIn('BADBUILD',str(outputs))
        with closing(Library(self.root)) as reopened:
            next_tips=reopened.experience(self.curr,{})
            self.assertEqual(next_tips[0],tips[0])
            self.assertIn('往局建议待核验',next_tips[1])
            self.assertIn('遇到同一据点反复受挫时换线',next_tips[1])
            self.assertLessEqual(len(next_tips),3)
            (self.curr/'observed-country.txt').write_text('4')
            self.assertNotIn('往局建议待核验',str(reopened.experience(self.curr,{})))
            (self.curr/'observed-country.txt').write_text('6')
            (self.curr/'money-factor.txt').write_text('3')
            self.assertNotIn('往局建议待核验',str(reopened.experience(self.curr,{})))

    def test_random_unseen_map_gets_one_conditional_tactic_only_on_opening(self):
        self.log('wave_reviews',[review(),dict(review(),frame=950,原因='目标守军过强')])
        self.lib.import_run(self.old)
        (self.curr/'observed-country.txt').write_text('4')
        (self.curr/'spawnmap.ini').write_text('[other]')
        tips=self.lib.experience(self.curr,{'帧':12})
        self.assertEqual(len(tips),1)
        self.assertIn('异图异阵营',tips[0])
        self.assertIn('再见',tips[0])
        self.assertFalse(self.lib.experience(self.curr,{'帧':4000}))
        self.assertTrue(self.lib.experience(self.curr,{'帧':4000,'敌方数量':{'HTNK':4}}))
        self.assertFalse(self.lib.experience(self.curr,{'帧':4000,'敌方数量':{'ANOTHER':1}}))

    def test_early_home_attack_before_first_sortie_uses_distinct_real_sample_times(self):
        # Reduced, anonymous observations from training game 005737.
        (self.old/'spawn_result.json').write_text('{"result":"lost"}')
        self.log('wave_reviews',[])
        self.log('events',[
            dict(frame=2352,kind='queue_result',product='GAPILE',value='已进入生产'),
            dict(frame=2696,kind='place_result',product='GAPILE',value='已落地',completed=True),
            dict(frame=4648,kind='place_result',product='GAPILL',value='已落地',completed=True),
            dict(frame=7824,kind='place_result',product='GAPILE',value='已落地',completed=True)])
        def field(frame,near,who='我',incoming=0):
            alarm=[[who+'兵营','右','步',incoming,0]] if incoming else []
            return dict(frame=frame,plan=dict(基地附近地面主攻人数=near,兵营与战车厂=[1,0],
                基地态势={'受压_区域设施来向敌兵估计可应对火力':alarm}))
        self.log('combined_arms',[field(5712,15),field(6352,5),field(6432,5,incoming=6)])
        p=dict(资金=97000,电力产耗=[58,40],我方数量={'GACNST':1,'GAPILE':1,'GAPILL':1},
               我方=[[1,'GACNST',45,137]],可锁定敌方ID型号坐标血量=[
                   [2,'INIT',46,136,70],[3,'HARP',37,139,150],[4,'FAR',130,90,150]],
               混编与出击=dict(基地附近地面主攻人数=2,兵营与战车厂=[1,0]),
               防御态势=dict(主基地=dict(各向炮塔数={'上':1},邻近可见威胁数={'右':24,'右下':11,'左':8})))
        self.log('observations',[dict(frame=5368,packet=dict(资金=97000,电力产耗=[0,40],
            防御态势=dict(主基地=dict(邻近可见威胁数={'右':1})))),dict(frame=7224,packet=p)])
        self.assertTrue(self.lib.import_run(self.old))
        stats=json.loads(self.lib.games()[0]['facts'])
        a=stats['开局防守']
        self.assertEqual(a['首次落地帧'],dict(兵营=2696,炮塔=4648))
        self.assertEqual(a['首次压家']['帧'],6432)
        self.assertEqual(a['首次压家']['附近地面主攻'],5)
        self.assertEqual(a['首次压家']['车厂'],0)
        self.assertEqual(a['压家前附近地面主攻峰值'],dict(帧=5712,人数=15))
        self.assertEqual(a['主基地防守观测']['主基地威胁下限'],43)
        self.assertEqual(a['主基地防守观测']['附近地面主攻'],2)
        self.assertEqual(a['主基地防守观测']['基地附近可见敌型样本'],{'INIT':1,'HARP':1})
        self.assertNotIn('45, 137',str(a))
        self.assertIn('反步',stats['赛后经验']['下局尝试'])
        def generate(cfg,payload,role,budget,metrics):
            self.assertEqual(json.loads(payload)['统计']['开局防守'],a)
            self.assertIn('首要复盘开局防守',role)
            return '{"建议":"若侦察见INIT聚集，可提前保兵营，用产线是否在场复核。","依据":["开局防守"]}'
        self.lib.analyze(self.old.name,{},generate)
        self.assertIn('往局建议待核验',self.lib.experience(self.curr,{})[1])
        (self.curr/'observed-country.txt').write_text('3')
        (self.curr/'money-factor.txt').write_text('1')
        tips=self.lib.experience(self.curr,dict(帧=3400))
        self.assertIn('F6432',tips[0])
        self.assertIn('异阵营',tips[0])
        self.assertIn('车厂0',tips[0])
        self.assertIn('F7224',tips[1])
        self.assertIn('至少43',tips[1])
        self.assertNotIn('缺电',str(tips))
        self.assertFalse(self.lib.experience(self.curr,dict(帧=20000)))

    def test_single_scout_or_allied_pressure_is_not_our_base_rush(self):
        self.log('combined_arms',[dict(frame=40,plan=dict(基地态势={
            '受压_区域设施来向敌兵估计可应对火力':[['盟兵营','左','步',30,0],['我车厂','左','步',1,0]]}))])
        self.log('observations',[dict(frame=80,packet=dict(资金=0,防御态势=dict(
            主基地=dict(邻近可见威胁数={'左':1}))))])
        self.log('events',[dict(frame=30,kind='queue_result',product='GAWEAP',value='已进入生产'),
                          dict(frame=70,kind='place_result',product='GAWEAP',value='已落地',completed=True)])
        opening=facts(self.old)['开局防守']
        self.assertNotIn('首次压家',opening)
        self.assertEqual(opening['首次落地帧'],{'车厂':70})

    def test_nested_evidence_and_only_an_entire_fenced_json_document(self):
        self.log('observations',[dict(frame=1,packet=dict(资金=50,电力产耗=[1,2],
            出兵与通行=dict(拥堵点数=2),并行反馈=dict(未明显接近移动目标=[100])) )])
        self.lib.import_run(self.old)
        def analyze(body):
            return self.lib.analyze(self.old.name,{},lambda *args:body)
        def wrap(obj):
            fence=chr(96)*3
            return fence+'json\r\n'+json.dumps(obj,ensure_ascii=False)+'\r\n'+fence
        good=dict(建议='若通道拥挤，可分批集结，用出厂观测复核。',
                  依据=['出口拥堵','瓶颈观测次数.移动受阻迹象','缺电'])
        for invalid in (wrap(dict(good,依据=['未发生的瓶颈'])),wrap(dict(good,依据=['移动受阻'])),
                        wrap(dict(good,建议='出口拥堵87次最频繁')),wrap(good)+' extra',wrap(good)+wrap(good)):
            with self.assertRaises(ValueError):
                analyze(invalid)
            self.assertIsNone(self.lib.games()[0]['review'])
        self.assertIn(good['建议'],analyze(wrap(good)))
        self.assertIn(good['建议'],str(self.lib.experience(self.curr,{})))

    def test_hidden_during_model_review_cannot_write_a_new_suggestion(self):
        self.lib.import_run(self.old)
        def hide_then_answer(*args):
            self.lib.hide(self.old.name)
            return '{"建议":"若缺电先恢复供电","依据":["缺电次数"]}'
        self.assertIsNone(self.lib.analyze(self.old.name,{},hide_then_answer))
        self.lib.unhide(self.old.name)
        self.assertIsNone(self.lib.games()[0]['review'])

    def test_named_enemy_and_withdrawal_need_matching_combat_evidence(self):
        self.lib.import_run(self.old)
        def advise(enemy,reason):
            body=dict(建议=f'若再见{enemy}且{reason}，可侦察后再进，用在编人数复核。',依据=['缺电次数'])
            return self.lib.analyze(self.old.name,{},lambda *args:json.dumps(body))
        for enemy,reason in [('UNKNOWN','目标已失效'),('LTNK','目标已失效'),('HTNK','缺防空掩护')]:
            with self.assertRaises(ValueError):
                advise(enemy,reason)
            self.assertIsNone(self.lib.games()[0]['review'])
        text=advise('HTNK、APOC','目标已失效')
        self.assertIn('依据：战役复盘',text)
        self.assertNotIn('缺电次数',text)

    def test_unknown_no_kill_no_causal_claim_and_opening_recovery(self):
        (self.old/'spawn_result.json').write_text('{}')
        self.log('wave_reviews',[])
        self.log('observations',[dict(frame=f,packet=dict(资金=money,电力产耗=[power,10],
            经济=dict(矿场数=1,矿车数=n),并行反馈={'近600帧出厂失败次数':4}))
            for f,money,power,n in [(6,0,0,0),(30,100,15,1)]])
        self.assertTrue(self.lib.import_run(self.old))
        stats=json.loads(self.lib.games()[0]['facts'])
        self.assertEqual(stats['瓶颈观测次数']['出厂失败'],2)
        self.assertEqual(stats['首次恢复观测帧'],dict(零资金=30,缺电=30,有矿场无车=30))
        self.assertIn('胜负未知',stats['赛后经验']['整局结果'])
        self.assertNotIn('击毁',str(stats['赛后经验']))
        self.assertIn('局部战果未知',stats['赛后经验']['交战样本'])
        self.assertIn('出厂失败',self.lib.experience(self.curr,{})[0])
        self.assertIn('缺电',self.lib.experience(self.curr,{'电力产耗':[1,2]})[0])
        (self.curr/'money-factor.txt').write_text('2')
        self.assertFalse(self.lib.experience(self.curr,{}))

    def test_country_overrides_and_only_tactics_transfer_between_factions_and_factors(self):
        (self.old/'observed-country.txt').write_text('11')
        (self.curr/'observed-country.txt').write_text('12')
        self.assertEqual(identity(self.old)[1],'11')
        self.assertEqual(identity(self.curr)[1],'6')
        self.lib.import_run(self.old)
        (self.curr/'money-factor.txt').write_text('1')
        tips=self.lib.experience(wd=self.curr,wire=self.wire)
        self.assertIn('异阵营',tips[0])
        self.assertIn('异倍率',tips[0])
        self.assertIn('HTNK',tips[0])
        self.assertNotIn('LTNK',str(tips))
        self.assertNotIn('资金',str(tips))
        self.assertNotIn('缺电',str(tips))
        self.assertFalse(self.get())
        (self.curr/'observed-country.txt').write_text('11')
        self.assertFalse(self.lib.career('11','team',wd=self.curr))
        self.assertFalse(self.lib.experience(*identity(self.curr),'team',wd=self.curr))
        (self.curr/'money-factor.txt').write_text('10')
        self.assertEqual(self.lib.career('11','team',wd=self.curr)['胜'],1)
        self.assertEqual(self.lib.experience(*identity(self.curr),'team',wd=self.curr)['胜局数'],1)

    def test_date_visibility_mode_and_switch_apply_without_reopening(self):
        self.lib.import_run(self.old)
        for name in ('team-20261202-180000','coop-20261201-110000'):
            shutil.copytree(self.old,self.old.with_name(name))
            self.assertTrue(self.lib.import_run(self.old.with_name(name)))
        self.assertTrue(self.lib.experience(self.curr,self.wire))
        self.assertEqual(self.lib.recall('上局',wd=self.curr)['往局']['局'],'20261201-120000')
        self.lib.hide(self.old.name)
        self.assertFalse(self.lib.experience(self.curr,self.wire))
        self.assertFalse(self.lib.experience(self.old,self.wire))
        self.assertFalse(self.lib.experience(*identity(self.curr),'team',wd=self.curr))
        self.assertFalse(self.lib.career('6','team',wd=self.curr))
        self.assertFalse(self.get())
        self.lib.unhide(self.old.name)
        with patch('settings_mo.read',return_value={'cross':False}):
            self.assertFalse(self.lib.experience(self.curr,self.wire))
            self.assertFalse(self.lib.recall('上局',wd=self.curr))
            self.assertFalse(self.get())
        (self.curr/'trial').touch()
        self.assertFalse(self.lib.experience(self.curr,self.wire))

    def test_migration_is_additive_and_does_not_recreate_or_overwrite_private_fields(self):
        self.lib.import_run(self.old)
        prior=json.loads(self.lib.games()[0]['facts'])
        prior.pop('赛后经验')
        prior.pop('目标结果')
        prior['旧栏']='保留'
        prior['历史战略']=['测试用旧战略']
        with self.lib.db:
            self.lib.db.execute('UPDATE games SET facts=?,review=?',(json.dumps(prior),'原建议'))
        self.lib.hide(self.old.name)
        self.lib.backfill()
        self.assertEqual(json.loads(self.lib.db.execute('SELECT facts FROM games').fetchone()[0]),prior)
        self.lib.unhide(self.old.name)
        self.assertEqual(self.lib.backfill(),{})
        after=self.lib.games()[0]
        self.assertEqual(after['review'],'原建议')
        record=json.loads(after['facts'])
        self.assertIn('赛后经验',record)
        self.assertEqual({k:record[k] for k in prior},prior)
        self.assertNotIn('测试用旧战略',str(self.lib.experience(self.curr,self.wire)))
        self.assertNotIn('原建议',str(self.lib.experience(self.curr,self.wire)))
        self.lib.backfill()
        self.assertEqual(self.lib.games()[0]['facts'],after['facts'])

    def test_role_specific_recall_and_hidden_games(self):
        self.assertTrue(self.lib.import_run(self.old))
        self.assertEqual(facts(self.old)['战役复盘']['完整波次'],1)
        self.assertIn('击毁1',self.get()[0]['记录'])
        self.assertIn('目标失效未确认摧毁',self.get()[0]['记录'])
        self.assertIn('近三波',self.lib.recall('上次怎么打')['往局'])
        self.assertFalse(self.lib.lessons(*identity(self.old),self.old,self.wire))
        self.lib.hide(self.old.name)
        self.assertFalse(self.get())
        self.lib.unhide(self.old.name)
        self.assertTrue(self.get())
        self.assertFalse(self.lib.lessons('other','2',self.curr,self.wire))
        self.assertFalse(self.lib.lessons(*identity(self.curr),self.curr.with_name('coop-20261201'),self.wire))
        (self.curr/'money-factor.txt').write_text('1')
        self.assertFalse(self.get())

    def test_changed_situation_cannot_replay_an_old_plan(self):
        self.lib.import_run(self.old)
        old={'可比往局':self.get()}
        self.assertTrue(relevant(old,self.wire['即时']))
        self.assertEqual(relevant(old,dict(敌方数量={'E1':8})),[])
        self.wire['即时']=dict(敌方数量={},资金=0)
        self.assertEqual(self.get()[0]['经济情形'],'零资金')
        self.assertEqual(relevant({'可比往局':self.get()},dict(资金=800)),[])
        self.wire['即时']=dict(敌方数量={})
        self.assertFalse(self.get())

    def test_different_map_requires_matching_enemy_and_friendly_composition(self):
        self.lib.import_run(self.old)
        (self.curr/'spawnmap.ini').write_text('[Map2]')
        self.assertTrue(self.get())
        self.wire['即时']['我方数量']={'DTRUCK':2}
        self.assertFalse(self.get())

    def test_old_log_has_only_retained_head_count_and_never_fabricates_deaths(self):
        first=dict(主力=dict(阶段='集结',兵力=26,目标=['HTNK',[4,5]],分工={'攻城':3}))
        second=dict(主力=dict(阶段='回撤',兵力=22,撤回原因='关键兵种不足'))
        self.log('wave_reviews',[])
        self.log('combined_arms',[dict(frame=i,plan=p) for i,p in enumerate((first,first,second,second))])
        self.lib.import_run(self.old)
        self.assertIn('伤亡战果未知',self.get()[0]['记录'])
        self.assertNotIn('4, 5',str(self.get()))
        self.assertEqual(facts(self.old)['战役复盘']['完整波次'],1)

    def test_trials_and_rolled_back_timelines_are_excluded(self):
        (self.old/'trial').touch()
        self.assertFalse(self.lib.import_run(self.old))
        self.log('observations',[dict(frame=i,packet=dict(资金=200)) for i in (640,80)])
        self.assertFalse(facts(self.old))

    def test_keep_negative_and_positive_evidence_without_flooding_model(self):
        row=review()
        failed=dict(row,原因='目标守军过强',确认击毁=0,击毁型号={})
        samples=[dict(row,frame=1)]+[dict(failed,frame=n) for n in range(2,10)]
        facts_row=archive(self.old,lambda wd,stream:samples)
        games=[dict(mapkey='Snow',result='胜',evidence=facts_row)]
        answer=choose(games,'Snow',10,self.wire['即时'])
        self.assertEqual(len(answer),2)
        self.assertEqual(answer[0]['该局同原因撤回波数'],8)
        self.assertIn('击毁1',answer[1]['记录'])
        self.assertLess(len(json.dumps(answer,ensure_ascii=False)),500)

    def test_session_migrates_legacy_history_and_submits_only_current_matches(self):
        self.lib.import_run(self.old)
        earlier=facts(self.old)
        earlier.pop('战役复盘')
        with self.lib.db:
            self.lib.db.execute('UPDATE games SET facts=?',(json.dumps(earlier),))
        sid='local'
        with closing(Store(self.curr)) as chat:
            chat.bind(sid)
        session=Session(self.curr,sid)
        packet=dict(self.wire['即时'],帧=400)
        memo=session.read({'即时':packet},0,{},[])
        self.assertIn('可比往局',memo)
        self.assertEqual(request_preview(session,packet),memo['可比往局'])
        self.assertFalse(request_preview(session,dict(packet,敌方数量={'SHK':3})))
        self.assertEqual(len(self.lib.games()),1)
        self.lib.hide(self.old.name)
        session.read({'即时':packet},0,{},[])
        self.assertFalse(request_preview(session,packet))


def replay(source):
    """Copy only game artifacts into a temporary root. Never opens the user's chat DB."""
    with TemporaryDirectory() as name, patch('settings_mo.read',return_value={'cross':True}):
        root=Path(name)
        old=root/'runs'/source.name
        current=root/'runs'/'team-replay'
        for wd in (old,current):
            wd.mkdir(parents=True)
            for filename in ('spawn.ini','spawnmap.ini','money-factor.txt'):
                shutil.copyfile(source/filename,wd/filename)
        for filename in ('mission.json','spawn_result.json','observations.jsonl','combined_arms.jsonl',
                         'wave_reviews.jsonl','receipts.jsonl','events.jsonl'):
            if (source/filename).is_file():
                shutil.copyfile(source/filename,old/filename)
        with closing(Library(root)) as lib:
            if not lib.import_run(old):
                raise ValueError('Select a completed skirmish with a recorded result')
            stats=json.loads(lib.games()[0]['facts'])
            evidence=stats.pop('战役复盘')
            # Simulate the pre-upgrade library. Backfill must retain all
            # existing statistics, not insert a second copy of the game.
            with lib.db:
                lib.db.execute('UPDATE games SET facts=?',(json.dumps(stats),))
            with closing(Store(current)) as chat:
                chat.bind('review')
            session=Session(current,'review')
            for obs in rows(old,'observations'):
                wire,packet=obs['wire'],obs['packet']
                session.read(wire,0,{},[])
                examples=request_preview(session,packet)
                if not examples or not any('相同敌型' in r for r in examples):
                    continue
                if request_preview(session,dict(packet,敌方数量={},资金=500,电力产耗=[50,20])):
                    raise AssertionError('Stale strategic evidence')
                if len(lib.games())!=1 or json.loads(lib.games()[0]['facts'])['战役复盘']!=evidence:
                    raise AssertionError('Migration mismatch')
                lib.hide(old.name)
                session.read(wire,0,{},[])
                if request_preview(session,packet):
                    raise AssertionError('Hidden game visible')
                return dict(历史局=old.name,完整波次=evidence['完整波次'],撤回原因=evidence['撤回原因'],
                            对照帧=packet['帧'],战略请求含=examples,敌情消失后清空=True,隐藏后移除=True)
            raise ValueError('No matching historical evidence for this recorded match')


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--replay':
        print(json.dumps(replay(Path(sys.argv[2])),ensure_ascii=False,indent=2))
    else:
        unittest.main()
