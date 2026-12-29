"""Offline VERA protocol helpers and tactical routines."""
import json
import math
from collections import Counter


def read(wd, key='state'):
    return json.loads((wd/(key+'.json')).read_bytes())


def record(wd, name, value):
    with (wd/(name+'.jsonl')).open('a', encoding='utf-8') as f:
        f.write(json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n')


def send(wd, state, orders, source='interactive'):
    """Single writer per run. Use exactly the snapshot the decisions are based on."""
    seq = max((state.get('ack') or {}).get('seq',0)+1,state['frame']+1)
    data=dict(session=state['session'],seq=seq,frame=state['frame'],orders=orders[:32])
    temp=wd/'orders.tmp'
    temp.write_text(json.dumps(data),encoding='utf-8')
    if (wd/'orders.json').exists():
        raise FileExistsError('unconsumed batch')
    temp.rename(wd/'orders.json')
    record(wd,'actions',dict(source=source,**data))
    return seq


def dist(a,b):
    return math.dist(a['cell'],b['cell'])


def by_side(s, side):
    return [o for o in s['objects'] if o['side']==side and o.get('hp') and o['hp']>0]


def report(s):
    return {k:s[k] for k in ('frame','timer','money','power','kills','losses','factories','ack','house','seat')} | {
        'locked':s.get('locked',False),
        'owned':dict(Counter(o['type'] for o in by_side(s,0))),
        'enemies':dict(Counter(o['type'] for o in by_side(s,2))),
        'available':[o['type'] for o in s['buildable']],
        'protected':{o['type']:o['hp'] for o in s['objects'] if (o['type'] or '').startswith('CAWA2')}}


class Defense:
    def __init__(self,mission):
        self.mission=mission
        self.last={}
        self.dawn=mission.get('scenario')=='AREDDAWN.MAP'

    def decide(self,s,*,production_only=False):
        own=by_side(s,0)
        enemies=[e for e in by_side(s,2) if not (e['type'] or '').startswith(('CA','PDPLANE'))]
        orders=[]
        tick=s['frame']
        def action(key,cooldown,op,**kw):
            if tick-self.last.get(key,-10000)>=cooldown and len(orders)<30:
                orders.append(dict(op=op,**kw))
                self.last[key]=tick

        counts=Counter(o['type'] for o in own)
        structures=[o for o in own if o['kind']==3]
        for o in own:
            if o['type']=='AMCV':
                action(o['id'],100,'deploy',units=[o['id']])
        f=s['factories']
        for k,fac in f.items():
            if fac['ready'] and fac['sites']:
                action(k,24,'place',cell=fac['sites'][0],product=fac['type'])
        costs={o['type']:o['cost'] or 0 for o in s['buildable']}
        funds=s['money'] or 0
        def buy(tab,types,reserve=0):
            nonlocal funds
            if tab in f:
                return
            for t in types:
                if t in costs and costs[t]<=funds-reserve:
                    action(tab,48,'queue',product=t)
                    funds-=costs[t]
                    return
        targets=['GAPOWR','GAPILE','GAREFN','GAWEAP','GAAIRC']
        plan=[t for t in targets if counts[t]==0]
        if s['power'][0] and s['power'][0]<s['power'][1]+10:
            plan.insert(0,'GAPOWR')
        buy('Building',plan)
        if self.dawn and counts['GACNST']:
            if counts['NASAM']<6 and s['power'][0]>=s['power'][1]+50:
                buy('Defense',['NASAM'],1000)
            elif counts['GAGUN']<10:
                buy('Defense',['GAGUN','GAPILL'],1300)
        if self.dawn and counts['GAWEAP'] and not counts['CMIN']:
            buy('Vehicle',['CMIN'])
        if counts['E1']+counts['GGI']<(110 if self.dawn else 40) and (not self.dawn or funds>3200):
            buy('Infantry',['GGI','E1'] if counts['E1']>counts['GGI'] else ['E1','GGI'],800 if plan else 0)
        if counts['MTNK']+counts['ETNK']+counts['FV']<26:
            buy('Vehicle',['FV','ETNK','MTNK'] if counts['FV']*2<counts['ETNK'] else ['ETNK','MTNK','FV','AHMV'],500)
        if production_only:
            return orders
        combat=[o for o in own if o['kind'] in (0,1,2) and o['type'] not in
                ('AMCV','CMIN','UMIN','ENGINEER','AMEDIC','CIV1','CIV2','CIV3','LCRF')]
        pentagon=[o for o in s['objects'] if (o['type'] or '').startswith('CAWA2')]
        anchors=pentagon or structures
        armor=[o for o in combat if o['kind']==1]
        if self.dawn and tick>20000 and pentagon:
            # Leave every third rifle team at the Pentagon. Redeploy the rest
            # as a mobile group even after loss of the vehicle factory.
            attackers=[o for o in combat if o['type'] in ('E1','GGI') and o['id']%3]
            candidates=[e for e in enemies if e['kind']!=2 and e['type']!='SAPC']
            if candidates and attackers:
                closest=min(candidates,key=lambda e:min(dist(b,e) for b in pentagon))
                for i in range(0,len(attackers),28):
                    group=attackers[i:i+28]
                    still=[o['id'] for o in group if o['deployed']]
                    if still:
                        action(('unpack',i),120,'toggle_deploy',units=still)
                    mobile=[o['id'] for o in group if not o['deployed'] and not o['target']]
                    if mobile:
                        action(('sweep',i),170,'attack_move',units=mobile,cell=closest['cell'])
                combat=[o for o in combat if o not in attackers]
        if self.dawn and tick>16500 and len(armor)>=6:
            # Now use the mobile reserve to clear the Soviet landing zones.
            strong=[o for o in enemies if o['type'] in ('SMCV','NACNST','NAWEAP')]
            targets=strong or [o for o in enemies if o['kind']!=2 and o['type']!='SAPC']
            if targets:
                point=min(targets,key=lambda e:dist(e,armor[0]))['cell']
                action('push',480,'attack_move',units=[o['id'] for o in armor][:40],cell=point)
                combat=[o for o in combat if o['kind']!=1]
        for unit in combat:
            uid=unit['id']
            if not unit['type'] or unit['target'] or unit['deployed'] or unit['kind']==2:
                continue
            near=sorted(enemies,key=lambda e:dist(unit,e)+(5 if e['kind']==3 else 0))
            if self.dawn and pentagon and unit['type'] in ('E1','GGI') and not unit['moving']:
                # Form a ring around the objective and a second screen at production.
                pos=min(dist(b,unit) for b in pentagon)
                at_base=any(b['type'] in ('GAPILE','GACNST','GAWEAP') and dist(b,unit)<12 for b in structures)
                if pos<13 or (at_base and uid%3!=0):
                    action(uid,90,'toggle_deploy',units=[uid])
                    continue
            if near and dist(unit,near[0])<=9:
                action(uid,32,'attack',units=[uid],target=near[0]['id'])
            elif not unit['moving'] and (anchors or s['seat']=='ally'):
                danger=[e for e in near if any(dist(e,b)<15 for b in anchors)]
                if danger:
                    action(uid,90,'attack_move',units=[uid],cell=danger[0]['cell'])
                elif self.dawn and tick>18000 and near and unit['kind']==1:
                    action(uid,180,'attack_move',units=[uid],cell=near[0]['cell'])
                elif self.dawn and unit['kind']==1 and tick<16000 and uid%2==0 and counts['GAPILE']:
                    b=next(o for o in structures if o['type']=='GAPILE')
                    if dist(unit,b)>10: action(uid,200,'attack_move',units=[uid],cell=b['cell'])
                elif s['seat']=='ally' and not near and unit['type']=='ETNK' and own and uid==next(o['id'] for o in own if o['type']=='ETNK') and '流浪车手' in self.mission['name']:
                    action('scout',900,'attack_move',units=[uid],cell=[125,105])
                elif s['seat']=='ally' and near:
                    action(uid,180,'attack_move',units=[uid],cell=near[0]['cell'])
                elif pentagon and min(dist(b,unit) for b in pentagon)>12:
                    x,y=pentagon[uid%len(pentagon)]['cell']
                    action(uid,180,'attack_move',units=[uid],cell=[x+uid%9-4,y+uid%7-3])
        return orders


OPS='move move_to_object stop attack attack_move guard deploy undeploy rally queue pause cancel place sell repair unload capture plant_c4 superweapon toggle_deploy force_attack sell_wall scatter set_primary enter harvest take_product plan_waypoint plan_connect plan_commit'.split()


def revalidate(old, live, orders):
    """Slow model responses must still refer to the same units, targets and queues."""
    if live['session']!=old['session'] or not 0<=live['frame']-old['frame']<900:
        return []
    before={o['id']:o for o in old['objects']}
    now={o['id']:o for o in live['objects']}
    def valid(i):
        return i in before and i in now and all(before[i][k]==now[i][k] for k in ('side','type'))
    accepted=[]
    for order in orders:
        if any(not valid(i) or now[i]['side']!=0 for i in order['units']):
            continue
        if order.get('target') is not None and not valid(order['target']):
            continue
        op=order['op']
        if op=='queue' and not any(o['type']==order.get('product') for o in live['buildable']):
            continue
        if op=='place' and not any(f['type']==order.get('product') and f['ready']
                                   and order.get('cell') in f['sites'] for f in live['factories'].values()):
            continue
        if op=='toggle_deploy' and any(now[i]['deployed']!=before[i]['deployed'] for i in order['units']):
            continue
        accepted.append(order)
    return accepted
