"""Upgrade availability and recovery through the portable AI's real MO rules."""
import json
import unittest

from bot_prompt import compact
from bot_rules import Options
from mission_memory import MissionMemory
from player_tools import situation
from production import BotPlayer, Capacity
from upgrade_slots import upgrade_rules


PARTS = ('YACVLT', 'YAPVLT', 'YAGVLT')


def seat():
    host = dict(id=42367, side=0, type='YATECH', kind=3, hp=1500, max=1500,
                cell=[90,91], upgrades=['YACVLT'], moving=0, target=None, deployed=0)
    return dict(session='chem', frame=27304, seat='ally', house=1,
                bot=dict(active=True, slot=2, domains=15, human_house=0),
                objects=[host], buildable=[dict(type=t, lane='Building', kind=3, cost=3000)
                                          for t in (*PARTS, 'YATECH', 'YAPOWR')],
                factories={}, money=50000, power=[1200,250], ack=None)


def finish(s, **changes):
    f = dict(type='YACVLT', ready=1, placement='upgrade', sites=[],
             host_type='YATECH', queued=1, progress=100)
    f.update(changes)
    s['factories']['Building'] = f
    return f


def packet(s):
    return json.loads(situation(dict(briefing='test'), s, MissionMemory(), {}, [], []))


class UpgradeTests(unittest.TestCase):
    def test_occupied_shared_slot_filters_prompt_tech_and_queue(self):
        s = seat()
        p = packet(s)
        live = json.loads(compact(p))
        self.assertEqual(live['建筑升级']['YATECH'], {'已建':1, '空槽':0, '已安装':{'YACVLT':1}})
        offered = p['当前操作']['可新建建筑及价格']['建筑']
        self.assertIn('YATECH', offered)
        tech = Capacity().describe(p).get('可攀科技及预留价格', {})
        for t in PARTS:
            with self.subTest(t=t):
                self.assertEqual(upgrade_rules()[t], ('YATECH',1))
                self.assertNotIn(t, offered)
                self.assertNotIn(t, tech)
                self.assertNotIn(t, Options(s).available)
                self.assertIn('升级槽已满', live['暂缓建造'][t])
                sent, errors, _ = BotPlayer().compile(s,s,[dict(op='queue', product=t, direction='右')])
                self.assertFalse(sent)
                self.assertTrue(errors)

    def test_cancel_after_grace_then_reopen_with_second_lab(self):
        s, bot = seat(), BotPlayer()
        finish(s)
        start = s['frame']
        for elapsed in range(0,64,8):
            s['frame'] = start + elapsed
            self.assertEqual(bot.advance(s), [])
            self.assertEqual(s['upgrade_wait']['YACVLT'][0], elapsed)
        s['frame'] = start + 64
        self.assertEqual(bot.advance(s), [dict(op='cancel', product='YACVLT', units=[])])
        s['frame'] += 8
        self.assertEqual(bot.advance(s), [])
        s['factories'].clear()
        s['frame'] += 8
        self.assertEqual(bot.advance(s), [])
        self.assertFalse(s['upgrade_wait'])
        self.assertIn('YAPOWR', Options(s).available)
        s['objects'].append(dict(s['objects'][0], id=42368, cell=[94,95], upgrades=[]))
        s['frame'] += 8
        p = packet(s)
        self.assertEqual(p['建筑升级']['YATECH']['空槽'], 1)
        self.assertTrue(set(PARTS).issubset(Options(s).available))
        tech = Capacity().describe(p)['可攀科技及预留价格']
        self.assertEqual(set(tech).intersection(PARTS), {'YAPVLT','YAGVLT'})
        sent, errors, _ = bot.compile(s,s,[dict(op='queue', product='YAGVLT', direction='右')])
        self.assertFalse(errors)
        self.assertEqual(sent, [dict(op='queue', product='YAGVLT', units=[])])
        bot.submitted()
        finish(s, type='YAGVLT', sites=[[94,95]])
        s['frame'] += 80
        self.assertEqual(bot.advance(s), [dict(op='place', product='YAGVLT', cell=[94,95], units=[])])

    def test_no_cancel_without_confirmed_stranding(self):
        for changes in (dict(type='YAPOWR', placement='building'), dict(type='UNKNOWN'),
                        dict(host_type='GAPOWR'), dict(ready=0), dict(sites=[[90,91]]),
                        dict(missing_sites=True), dict(free=True), dict(constructing=True),
                        dict(reserved=True)):
            with self.subTest(changes=changes):
                s, bot = seat(), BotPlayer()
                f = finish(s, **changes)
                if f.pop('missing_sites', False):
                    del f['sites']
                if f.pop('free', False):
                    s['objects'][0]['upgrades'] = []
                if f.pop('constructing', False):
                    s['objects'].append(dict(s['objects'][0], id=2, upgrades=[], constructing=True))
                if f.pop('reserved', False):
                    s['reserved_buildings'] = ['YACVLT']
                self.assertEqual(bot.advance(s), [])
                s['frame'] += 128
                self.assertEqual(bot.advance(s), [])
                self.assertFalse(s['upgrade_wait'])

    def test_transient_legal_preview_restarts_grace_period(self):
        s, bot = seat(), BotPlayer()
        f = finish(s)
        self.assertEqual(bot.advance(s), [])
        s['frame'] += 56
        f['sites'] = [[90,91]]
        self.assertEqual(bot.advance(s), [])
        s['frame'] += 8
        f['sites'] = []
        self.assertEqual(bot.advance(s), [])
        self.assertEqual(s['upgrade_wait']['YACVLT'][0], 0)
        s['frame'] += 64
        self.assertEqual(bot.advance(s), [dict(op='cancel', product='YACVLT', units=[])])


if __name__ == '__main__':
    unittest.main()
