"""Player utterances and fresh seat observations. No game, model or network required."""
import unittest

from battle_map import Grid
from direct_orders import DirectOrders


def actor(i, code='HTNK', kind=1, side=0, cell=(90,90), **kw):
    return dict(dict(id=i,type=code,kind=kind,side=side,owner=side,armed=True,
                     hp=100,cell=list(cell)),**kw)


def state(*objects):
    return dict(frame=100,bot={'human_house':1},objects=list(objects))


class DirectOrderTests(unittest.TestCase):
    def setUp(self):
        self.d=DirectOrders(Grid(96,2,2,92,80))

    def test_player_speech(self):
        groups={'follow':['跟我走','你的部队要团结在我旁边，不能乱冲','严格跟着我，一步不离，这里容易死',
                          '一会我们就要派人来，你就要操作部队了。现在先到我旁边集结不打人'],
                'retreat':['撤','撤回来','你部队撤回来','听不懂吗？撤回来！'],
                'come':['过来','来我这'],'direction':['往东走'],'bridge':['过桥'],
                'kirov':['基洛夫炸对面基地'],'hospital':['工程师占领医院'],
                'shock':['打死磁暴兵，然后撤回来']}
        for kind,phrases in groups.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertTrue(self.d.receive(self.d.mid+1,phrase))
                    self.assertEqual(self.d.kind,kind)
        for phrase in ['不要跟我走','怎么不过桥','基洛夫别炸对面基地','造几个基洛夫',
                       '如果过桥会怎样','基洛夫炸对面基地吗？','撤退了吗','造一个基地在我旁边',
                       '我过桥了','对面坦克来了','有基洛夫炸我方基地','我已经过桥了','还记得我说的跟我走吗']:
            with self.subTest(phrase=phrase):
                self.assertFalse(self.d.receive(self.d.mid+1,phrase))
        self.assertEqual(self.d.kind,'shock')

    def test_follow_human_only_excluding_reserved_and_noncombatants(self):
        self.d.receive(1,'跟我走')
        s=state(actor(1),actor(2,'HARV'),actor(3,'ENGINEER',0),actor(4,'SMCV'),
                actor(5),actor(6,side=1,computer_ally=True),actor(7,side=2))
        self.assertEqual(self.d.advance(s,reserved={5}),[])
        self.assertIn('真人',self.d.status)
        player=actor(8,side=1,cell=(70,70))
        s['objects'].append(player)
        action=[dict(op='move',units=[1],cell=[70,70])]
        self.assertEqual(self.d.advance(s,{5},hold=True),action)
        self.assertEqual(self.d.reserved,{1})
        self.d.receipt(action,{'statuses':['Ok']},100)
        s['frame']+=100
        self.assertEqual(self.d.advance(s,{5}),[])
        player['cell']=[60,70]
        self.assertEqual(self.d.advance(s,{5})[0]['cell'],[60,70])
        s['objects'][0]['cell']=[60,70]
        self.assertEqual(self.d.advance(s,{5}),[])
        self.assertTrue(self.d.active)
        self.assertFalse(self.d.receive(1,'往东走'))
        self.d.clear()
        self.assertFalse(self.d.receive(1,'跟我走'))
        self.assertFalse(self.d.active)

    def test_come_overrides_passing_attackers_and_retreat_uses_yard(self):
        self.d.receive(1,'过来')
        ally=actor(2,side=1,cell=(91,90))
        s=state(actor(1,moving=True,destination=[60,60]),ally)
        self.assertEqual(self.d.advance(s)[0]['cell'],[91,90])
        self.d.receive(2,'撤回来')
        s=state(actor(1),actor(2,'NACNST',3,cell=(72,72)))
        self.assertEqual(self.d.advance(s)[0]['cell'],[72,72])
        s['objects'][0]['cell']=[72,73]
        self.assertEqual(self.d.advance(s),[])
        self.assertFalse(self.d.active)

    def test_named_seals_follow_only_player_seals(self):
        self.d.receive(1,'海豹部队跟着我的海豹部队')
        s=state(actor(1),actor(2,'GHOST',0),actor(3,side=1))
        self.assertEqual(self.d.advance(s),[])
        s['objects'].append(actor(4,'GHOST',0,1,(78,90)))
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[2],cell=[78,90])])

    def test_direction_is_screen_east_and_never_keeps_marching(self):
        self.d.receive(1,'往东走')
        s=state(actor(1))
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[1],cell=[99,81])])
        s['objects'][0]['cell']=[95,85]
        s['frame']+=300
        self.assertEqual(self.d.advance(s),[])
        self.assertEqual(self.d.goal,(99,81))
        s['objects'][0]['cell']=[99,81]
        self.assertEqual(self.d.advance(s),[])
        self.assertFalse(self.d.active)

    def test_bridge_waits_for_known_connected_opposite_bank(self):
        self.d.receive(1,'过桥')
        s=state(actor(1,cell=(45,50)))
        s['survey']=dict(frame=100,roads=[[50,42,49,0,0],[50,50,56,0,2]])
        self.assertEqual(self.d.advance(s),[])
        self.assertIn('完整桥段',self.d.status)
        s['survey']['roads'].append([50,57,66,0,0])
        s['frame']+=48
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[1],cell=[61,50])])

    def test_kirov_scouts_team_sighting_then_locks_original_no_retarget(self):
        self.d.receive(1,'基洛夫炸对面基地')
        s=state(actor(1,'ZEP'),actor(2),actor(3,'NACNST',3,1),actor(4,'NAWEAP',3,2))
        self.assertEqual(self.d.advance(s),[])
        self.assertIn('不盲炸',self.d.status)
        site=actor(5,'NACNST',3,2,(60,60),shared=True)
        s['objects'].append(site)
        self.assertEqual(self.d.advance(s,hold=True),[])
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[1],cell=[60,60])])
        s['objects'].append(actor(6,'GACNST',3,2,(80,80)))
        site['shared']=False
        self.assertEqual(self.d.advance(s),[dict(op='attack',units=[1],target=5)])
        self.assertEqual(self.d.advance(s),[])
        site['side']=1
        self.assertEqual(self.d.advance(s),[])
        self.assertFalse(self.d.active)
        self.assertIn('未转攻',self.d.status)

    def test_kirov_no_new_attack_after_target_lost(self):
        self.d.receive(1,'基洛夫炸对面基地')
        s=state(actor(1,'ZEP'),actor(2,'GACNST',3,2))
        self.assertEqual(self.d.advance(s)[0]['target'],2)
        s['objects'][-1]=actor(3,'NACNST',3,2)
        self.assertEqual(self.d.advance(s),[])
        self.assertFalse(self.d.active)

    def test_hospital_one_engineer_only_no_friendly_capture(self):
        self.d.receive(1,'工程师占领医院')
        s=state(actor(1),actor(2,'SENGINEER',0),actor(3,'ENGINEER',0),
                actor(4,'CATHOSP',3,1),actor(5,'CAFHOSP',3,3))
        self.assertEqual(self.d.advance(s,{3}),[dict(op='capture',units=[2],target=5)])
        s['objects'][-1]['side']=0
        self.assertEqual(self.d.advance(s),[])
        self.assertFalse(self.d.active)

    def test_shock_runs_only_named_mission_then_returns(self):
        self.d.receive(1,'打死磁暴兵，然后撤回来')
        s=state(actor(1),actor(2,'SHK',0,2),actor(3,side=1,cell=(64,77)))
        self.assertEqual(self.d.advance(s),[dict(op='attack',units=[1],target=2)])
        s['objects'][1]=actor(4,'SHK',0,2)
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[1],cell=[64,77])])

    def test_mo_shock_troopers_only_original_squad(self):
        self.d.receive(1,'打死磁暴兵，然后撤回来')
        s=state(actor(1,'VIRUS',0,0,(126,130)),actor(2,'SHOCK',0,2,(137,137)),
                actor(3,'SHOCK',0,2,(137,138)),actor(4,'SHOCK',0,2,(150,150)))
        self.assertEqual(self.d.advance(s),[dict(op='attack',units=[1],target=2)])
        s['objects'][1]['hp']=0
        self.assertEqual(self.d.advance(s),[dict(op='attack',units=[1],target=3)])
        s['objects'][2]['shared']=True
        s['objects'][0]['cell']=[135,135]
        self.assertEqual(self.d.advance(s),[dict(op='move',units=[1],cell=[126,130])])

    def test_group_limit_and_retry_only_rejected(self):
        self.d.receive(1,'往东走')
        s=state(*(actor(i+1) for i in range(72)))
        first=self.d.advance(s,limit=1)
        self.assertEqual(len(first[0]['units']),64)
        self.d.receipt(first,{'statuses':['Ok']},100)
        second=self.d.advance(s)
        self.assertEqual(second[0]['units'],list(range(65,73)))
        self.d.receipt(second,{'statuses':['Rejected']},100)
        self.assertEqual(self.d.advance(s),[])
        s['frame']+=8
        self.assertEqual(self.d.advance(s),second)
