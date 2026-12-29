"""Exercise post-match migration and the exact tactical/strategic projections offline."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from battle_memory import Battle
from chat_store import Store
from session_context import Session, compact_memory
from strategy_lane import StrategyLane
from team_archive import Library,rows
from test_war_lessons import snapshot,finish
from war_lessons import archive,experience,formation_note


def wave(f,reason='兵力损失过大',phase='攻坚'):
    return dict(frame=f,持续帧=80,出发=10,剩余=7,原因=reason,结束阶段=phase,确认损失=0,
                锁定期间可见掉血目标={'SHK':1},兵力质量=dict(人数=10,轻装占比=90,前排装甲=1,地面车辆=1,
                折算战力=6.8,实血率=95,前排有效血量=400,建议人数=27,uid=900031,决策='丢弃自由文本'))


class FormationMemory(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.old=self.root/'runs'/'team-20261201-100000'
        self.now=self.old.with_name('team-20261201-110000')
        for wd in self.old,self.now:
            wd.mkdir(parents=True)
            (wd/'money-factor.txt').write_text('10')
            (wd/'spawnmap.ini').write_text('[Map]')
            (wd/'spawn.ini').write_text('[HouseCountries]\nMulti2=7\n[HouseHandicaps]\nMulti2=1')
        (self.old/'mission.json').write_text('{"name":"sample"}')
        (self.old/'spawn_result.json').write_text('{"result":"won"}')
        self.log('observations',[dict(frame=1,session='one',packet=dict(资金=30000))])
        self.log('wave_reviews',[wave(100),wave(200),wave(300,'队形分散或推进受阻','集结')])
        fake=patch('settings_mo.read',return_value={'cross':True})
        fake.start()
        self.addCleanup(fake.stop)

    def log(self,name,records):
        (self.old/(name+'.jsonl')).write_text(''.join(json.dumps(row)+'\n' for row in records))

    def test_departure_counts_not_survivors_and_no_free_text(self):
        s,w=snapshot()
        b=Battle()
        b.wave(s,w,[])
        changes=finish(s,w)
        q=dict(wave(100)['兵力质量'],人数=3,轻装占比=67,折算战力=2.5)
        w.lessons[-1]['summary'].update(兵力质量=q,结束阶段='推进')
        row=b.wave(s,w,changes)
        self.assertEqual(row['兵力质量']['人数'],3)
        self.assertEqual(row['剩余'],1)
        self.assertEqual(row['结束阶段'],'推进')
        self.assertNotIn('丢弃',str(row))
        self.assertNotIn('900031',str(row))

    def test_summary_uses_all_waves_and_separates_stalls_from_combat(self):
        records=[wave(100),wave(200,'队形分散或推进受阻','集结'),wave(300,'队形分散或推进受阻','推进')]
        records+=[dict(wave(400),确认击毁=1,击毁型号={'NACNST':1})]
        records+=[wave(n*100,'目标已失效') for n in range(5,20)]
        self.log('wave_reviews',records)
        a=archive(self.old,rows)
        self.assertEqual(len(a['波次样本']),12)
        g=a['编成对照']['轻装少甲']
        self.assertEqual(g['波次'],19)
        self.assertEqual(g['确认摧毁产线波次'],1)
        self.assertEqual(g['交火重损撤回'],2)
        self.assertEqual(g['目标失效战果未知'],15)
        self.assertEqual(g['集结受阻'],1)
        self.assertEqual(g['推进受阻'],1)
        self.assertIn('多集结',formation_note(a))

    def test_do_not_infer_battle_from_disappearance_or_assembly_failure(self):
        a=dict(wave(100),锁定期间可见掉血目标={})
        self.log('wave_reviews',[a,wave(200,phase='集结'),wave(300,'目标已失效'),
                                 dict(wave(400),兵力质量={'人数':10,'前排装甲':1,'轻装占比':101})])
        summary=archive(self.old,rows)
        group=summary['编成对照']['轻装少甲']
        self.assertEqual(group['波次'],3)
        self.assertNotIn('交火重损撤回',group)
        self.assertNotIn('确认击毁波次',group)
        self.assertIsNone(formation_note(summary))

    def test_legacy_join_by_first_sight_needs_complete_roster(self):
        records=[wave(100),wave(200)]
        for r in records:
            del r['兵力质量'],r['结束阶段']
        self.log('wave_reviews',records)
        ids=list(range(19990,20000))
        self.log('combined_arms',[dict(frame=f,plan={'主力':{'阶段':'推进'}},members=ids) for f in (20,120)])
        units=[[i,'INIT',[81,42],100,0,None] for i in ids]
        units[0][1:4]=['CTNK',[81,42],510]
        self.log('movement',[dict(frame=32,units=units),dict(frame=56,units=units),
                             dict(frame=136,units=units[1:])])
        a=archive(self.old,rows)
        first,partial=a['波次样本']
        self.assertEqual(first['兵力质量']['前排装甲'],1)
        self.assertEqual(first['兵力质量']['轻装占比'],90)
        self.assertEqual(first['结束阶段'],'推进')
        self.assertNotIn('兵力质量',partial)
        self.assertNotIn('19990',str(a))
        self.assertNotIn('[81, 42]',str(a))
        self.log('movement',[dict(frame=136,units=units),dict(frame=32,units=units)])
        self.assertFalse(archive(self.old,rows)['编成对照'])

    def test_same_country_and_money_only_no_quit_or_unidentified_faction(self):
        a=archive(self.old,rows)
        g=dict(stats={'战役复盘':a},day='20261201-100000',country='7',result='胜',mapkey='a')
        for country,factor,result in [('6',10,'胜'),('7',1,'胜'),('7',10,'退出')]:
            messages=experience([dict(g,result=result)],'a',country,factor,{'帧':15000})
            self.assertNotIn('轻装',str(messages))
        for country in ('-1','random'):
            self.assertFalse(experience([dict(g,country=country)],'a',country,10,{'帧':15000}))
        self.assertIn('轻装',experience([g],'other','7',10,{'帧':15000})[0])

    def test_existing_record_upgraded_once_and_strategy_sees_same_country(self):
        with closing(Library(self.root)) as lib:
            self.assertTrue(lib.import_run(self.old))
            legacy=json.loads(lib.games()[0]['facts'])
            legacy['赛后经验']={'历史记录':'保留'}
            a=legacy['战役复盘']
            del a['编成对照'],a['编成版本']
            for row in a['波次样本']:
                del row['兵力质量'],row['结束阶段']
            with lib.db:
                lib.db.execute('UPDATE games SET facts=?, review=?',(json.dumps(legacy),'旧复盘'))
            lib.backfill()
            fresh=lib.games()[0]
            self.assertEqual(fresh['review'],'旧复盘')
            self.assertEqual(json.loads(fresh['facts'])['赛后经验']['历史记录'],'保留')
            self.assertIn('装甲',lib.recall('上局集结怎么了')['往局']['赛后经验']['编成对照'])
            with patch('war_lessons.archive',side_effect=AssertionError('already upgraded')):
                lib.backfill()
            with closing(Store(self.now)) as chat:
                chat.bind('current')
            memory=Session(self.now,'current')
            packet={'帧':400,'资金':10000}
            tips=memory.read({'即时':packet},0,{},[])
            lesson=tips['往局经验'][0]
            self.assertIn('同阵营',lesson)
            self.assertIn('轻装',lesson)
            self.assertEqual(compact_memory(tips)['往局经验'],[lesson])
            cfg=dict(model='offline',strategy_mode='advisory',_memory=memory)
            lane=StrategyLane(cfg,0)
            with patch('strategy_lane.threading.Thread') as thread:
                self.assertTrue(lane.offer(cfg,dict(packet,_battle_options={'目标':{}}),'',20,40))
                messages=thread.call_args.kwargs['args'][1]
                self.assertEqual(json.loads(messages[-1]['content'])['往局经验'][0],lesson)
            lib.hide(self.old.name)
            self.assertNotIn('往局经验',memory.read({'即时':packet},0,{},[]))

    def interrupted(self):
        from team_archive import identity
        # A separate disposable arena. Normal personal archives must reject it.
        self.old.joinpath('spawn_result.json').unlink()
        self.old.joinpath('closed').touch()
        meta=dict(seed=211,countries=[7,1,2],factor=10,credits=10000,map_sha256=identity(self.old)[0])
        for wd in self.old,self.now:
            wd.joinpath('trial').touch()
            wd.joinpath('.vera20k-isolated-spawn').touch()
            wd.joinpath('arena.json').write_text(json.dumps(dict(meta,run=wd.name)))
        state=dict(session='one',seat='player',house=0,player_survey=True,money=100000)
        self.old.joinpath('opening.json').write_text(json.dumps(dict(state,frame=0)))
        self.old.joinpath('state.json').write_text(json.dumps(dict(state,frame=640)))
        verdict=dict(meta,run=self.old.name,valid=False,verdict='unverified',engine={},
                     error='TimeoutError(test)',wall_seconds=5401,end=dict(frame=640),
                     human_messages=0,sources={'local_model':10},strata_decisions=10,
                     observed_factor=10,statuses={'Ok':24})
        self.old.joinpath('verdict.json').write_text(json.dumps(verdict))
        self.log('actions',[dict(frame=20,session='one',source='local_model')])
        self.log('combined_arms',[dict(frame=f,plan={'主力':{'阶段':'回撤','撤回原因':'兵力损失过大'}})
                                  for f in (100,200)])
        return verdict

    def test_timeout_requires_explicit_import_and_never_counts_as_a_game(self):
        self.interrupted()
        with closing(Library(self.root)) as lib:
            self.assertFalse(lib.import_unsettled(self.old,enabled=True))
            with patch('team_archive.real_run',return_value=True):
                self.assertFalse(lib.import_unsettled(self.old))
                self.assertFalse(lib.import_run(self.old))
                self.assertTrue(lib.import_unsettled(self.old,enabled=True))
                self.assertFalse(lib.import_unsettled(self.old,enabled=True))
                lib.backfill()
                self.assertFalse(lib.games())
                self.assertFalse(lib.notes())
                self.assertFalse(lib.career('7','team',wd=self.now))
                self.assertFalse(lib.experience(self.old,{}))
                self.assertFalse(lib.stats()['未结算或退出'])
                self.assertFalse(lib.search('集结'))
                note=lib.experience(self.now,{})[0]
                self.assertIn('未结算',note)
                self.assertIn('轻装少甲2波',note)
                self.assertNotIn('集结受阻',note)
                for token in ['胜','负','建议','若仍','900031','卡住']:
                    self.assertNotIn(token,note)
                (self.now/'money-factor.txt').write_text('1')
                self.assertFalse(lib.experience(self.now,{}))
                (self.now/'money-factor.txt').write_text('10')
                (self.now/'observed-country.txt').write_text('3')
                self.assertFalse(lib.experience(self.now,{}))
                (self.now/'observed-country.txt').write_text('7')
                self.assertTrue(lib.experience(self.now,{}))
                lib.hide(self.old.name)
                self.assertFalse(lib.experience(self.now,{}))
                lib.unhide(self.old.name)
                self.assertTrue(lib.experience(self.now,{}))
                (self.old/'spawn_result.json').write_text('{"result":"lost"}')
                self.assertFalse(lib.experience(self.now,{}))

    def test_timeout_rejects_foreign_session_incomplete_or_unverified_records(self):
        verdict=self.interrupted()
        with closing(Library(self.root)) as lib,patch('team_archive.real_run',return_value=True):
            for change in [dict(human_messages=1),dict(valid=True),dict(wall_seconds=5399),
                           dict(error='RuntimeError(other)'),dict(sources={'player_priority':1}),
                           dict(observed_factor=5),dict(strata_decisions=0),dict(engine={'result':'quit'})]:
                with self.subTest(change=change):
                    (self.old/'verdict.json').write_text(json.dumps(dict(verdict,**change)))
                    self.assertFalse(lib.import_unsettled(self.old,enabled=True))
            (self.old/'verdict.json').write_text(json.dumps(verdict))
            self.log('observations',[dict(session='one',frame=20),dict(session='other',frame=40)])
            self.assertFalse(lib.import_unsettled(self.old,enabled=True))
            self.log('observations',[dict(session='one',frame=20)])
            self.log('combined_arms',[])
            self.assertFalse(lib.import_unsettled(self.old,enabled=True))
