"""Cloning Vats are a unique Epsilon production upgrade, not a spare barracks."""
import unittest

from factory_space import building_cells, clear_sites, gate
from production import BotPlayer
from test_super_build import room, state, building
from upgrade_slots import mo_rules


def position(plug='YAPVLT',offers=('NACLON',)):
    s=state(['YACNST','YABRCK','YARIREFN','YAWEAP','YAPSIS','YATECH'],offers)
    s['objects'][-1]['upgrades']=[plug] if plug else []
    s['power']=[4570,4205]
    s['money']=498288
    s['frame']=54440
    s['factories']['Infantry']=dict(type='INIT',queued=6)
    return s


class CloningVat(unittest.TestCase):
    def setUp(self):
        self.player=BotPlayer()
        self.b=room()

    def issued(self,s,blocked=()):
        return [(a['op'],a['product']) for a in self.b.advance(s,self.player,blocked)]

    def test_all_real_attachments_and_no_strategy_hint(self):
        rules=mo_rules()
        self.assertEqual(rules['naclon']['prerequisite'],'anyplug,yacnst')
        for plug in rules['genericprerequisites']['anyplug'].upper().split(','):
            with self.subTest(plug=plug):
                self.b=room('SWNone')
                s=position(plug,('NACLON','YABRCK','YAWEAP','YAPPET'))
                s.update(_doctrine={'capacity':'hold'},forces={'暂缓常规补兵':'出口拥堵'})
                self.assertEqual(self.issued(s),[('queue','NACLON')])
                self.assertIn('克隆缸',self.b.status)
                self.assertEqual(self.player.placement.plans['Building'],('NACLON','就近'))

    def test_tech_attachment_before_repeated_producers_then_vat(self):
        for plug in ('YAPVLT','YACVLT','YAGVLT'):
            with self.subTest(plug=plug):
                self.b=room()
                s=position(None,('YABRCK','YAWEAP',plug))
                self.assertEqual(self.issued(s),[('queue',plug)])
                s['frame']+=200
                s['objects'][-1]['upgrades']=[plug]
                s['buildable'].append(dict(type='NACLON',cost=3000,lane='Building',kind=3))
                self.assertEqual(self.issued(s),[('queue','NACLON')])

    def test_respect_real_sidebar_faction_and_map(self):
        self.assertFalse(self.issued(position(offers=('NACLON1','YACLON','YAPPXT','YACXST'))))
        fake=position()
        fake['objects'][0]['type']='YACXST'
        self.assertFalse(self.issued(fake))
        wrong=position()
        wrong['buildable'][0]['lane']='Defense'
        self.assertFalse(self.issued(wrong))
        for settings in (dict(settings='TechLevel=8'),dict(extra='[NACLON]\nTechLevel=11'),
                         dict(extra='[NACLON]\nCloning=no')):
            self.b=room(**settings)
            self.assertFalse(self.issued(position()))

    def test_supply_then_vat_without_repeated_generators(self):
        s=position(offers=('YAPOWR','NACLON'))
        s['power']=[1100,1000]
        self.assertEqual(self.issued(s),[('queue','YAPOWR')])
        s['frame']+=200
        s['objects'].append(building(31,'YAPOWR',constructing=True))
        self.assertFalse(self.issued(s))
        s['objects'][-1]['constructing']=False
        s['frame']+=80
        s['power']=[1300,1000]
        self.assertEqual(self.issued(s),[('queue','NACLON')])

    def test_existing_vat_only_own_or_under_construction(self):
        s=position()
        s['objects'].append(building(60,'NACLON',constructing=True,hp=0))
        self.assertFalse(self.issued(s))
        s['objects'][-1].update(constructing=False,hp=1100)
        self.assertFalse(self.issued(s))
        s['objects'][-1].update(hp=0)
        s['objects'].append(building(61,'NACLON',side=1,shared=True))
        self.assertEqual(self.issued(s),[('queue','NACLON')])

    def test_player_reservations_funds_and_building_lane(self):
        s=position()
        self.assertFalse(self.issued(s,{'Building'}))
        for update in (dict(_player_reserve=3000),dict(reserved_buildings=['NACLON']),
                       dict(money=7999),dict(money=9000,commitments=[dict(balance=1500)]),
                       dict(factories={'Building':dict(type='YAWEAP',queued=1)})):
            self.assertFalse(self.issued(dict(s,**update)))
        self.assertEqual(self.issued(s),[('queue','NACLON')])
        s['frame']+=8
        self.assertFalse(self.issued(s))

    def test_resume_ready_vat_avoid_obstacle_and_retry_new_cell(self):
        s=position(offers=())
        s['objects'].append(building(90,'YAPOWR',cell=[89,86]))
        s['factories']['Building']=dict(type='NACLON',ready=True,placement='building',
                                         sites=[[87,85],[88,89]])
        self.assertFalse(self.issued(s))
        self.assertEqual(self.b.locked,{'Building'})
        self.assertEqual(self.player.advance(s),[dict(op='place',product='NACLON',cell=[88,89],units=[])])
        s['frame']+=8
        s['factories']['Building']['sites'].append([92,90])
        self.player.placement.observe(s,[dict(kind='place_result',product='NACLON',cell=[88,89],completed=False)])
        self.assertFalse(self.issued(s))
        self.assertEqual(self.player.advance(s),[dict(op='place',product='NACLON',cell=[92,90],units=[])])

    def test_future_buildings_leave_the_cloning_exit_free(self):
        vat=building(90,'NACLON',cell=[87,85])
        self.assertEqual(len(building_cells(vat)),4)
        self.assertEqual(gate(vat),(89,86))
        cells=[[89,86],[92,90]]
        self.assertEqual(clear_sites(dict(objects=[vat]),'YAPOWR',cells),[[92,90]])
