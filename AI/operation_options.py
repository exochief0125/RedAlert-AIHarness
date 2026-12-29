"""Optional local-seat actions. Use only observed objects and explored terrain."""
from collections import deque
from math import dist

from battle_map import Grid
from capabilities import enabled, items, manual_carrier, manual_power_issue
from defense_layout import GUNS
from factory_space import building_cells,apron
from oil_claim import _safe
from player_tools import ready
from raid_target import TYPES
from super_build import GOALS,SuperBuild
from unit_roles import profile
from upgrade_slots import mo_rules

CRAFT={'LCRF','SAPC','YHVR','SEAT'}
STRIKES={'nukespecial','lightningstormspecial','psychicdominatorspecial',
         'greattempestspecial','harbingerspecial'}
IRON='ironcurtainspecial'
INDUSTRY=GOALS|TYPES['factory']|TYPES['yard']|TYPES['tech']|TYPES['barracks']|{'FAHARB'}


def _grid(s):
    bounds=(s.get('_map') or {}).get('bounds') or s.get('_wave_grid')
    return Grid(**bounds) if bounds else None


def _free(u,busy):
    return (u['id'] not in busy and u['side']==0 and u['kind'] in (0,1)
            and u.get('mission') in (0,5,11,13) and not u.get('deployed')
            and not u.get('shared') and not u.get('target') and not u.get('moving')
            and not u.get('Transport') and not u.get('TargetInRange') and not u.get('bunker_id')
            and not u.get('MindControlled') and not u.get('mind_controlled')
            and not u.get('iron_curtain_frames') and u['hp']*2>=(u.get('max') or 1)
            and (not u.get('destination') or dist(u['destination'],u['cell'])<=2))


def _rule(u):
    return mo_rules().get(u['type'].lower(),{})


def _spy(available,foes,busy):
    spies=[u for u in available if u['kind']==0 and enabled(_rule(u),'agent')
           and enabled(_rule(u),'infiltrate') and not _rule(u).get('fakeof')]
    if not spies:
        return
    alarms=[]
    targets=[]
    for e in foes:
        r=_rule(e)
        if enabled(r,'detectdisguise'):
            alarms.append((e['cell'],int(r.get('detectdisguiserange',r.get('sight',7)))+2))
        if (e['id'] in busy or e['kind']!=3 or e.get('shared') or not enabled(r,'spyable')
                or r.get('fakeof')):
            continue
        if enabled(r,'spyeffect.resetsuperweapons'):
            effect='干扰超武'
        elif e['type'] in TYPES['power']:
            effect='断电'
        elif r.get('spyeffect.stolenmoneyamount'):
            effect='夺取资金'
        elif enabled(r,'spyeffect.unitveterancy'):
            effect='获取训练加成'
        else:
            continue
        targets.append((e,effect))
    choices=[]
    for u in spies:
        for e,effect in targets:
            d=dist(u['cell'],e['cell'])
            if d<=20 and _safe(u['cell'],e['cell'],alarms):
                choices.append((d,u['id'],e['id'],u['type']+'潜入'+e['type']+'尝试'+effect))
    if choices:
        _,spy,target,goal=min(choices)
        return dict(目的=goal,指令=dict(op='capture',units=[spy],target=target))


def _denied(row,pos,foes):
    tags=items(row,'sw.inhibitors')
    for e in foes:
        if e['type'].lower() not in tags or not e.get('Online',1):
            continue
        spec=_rule(e)
        radius=float(spec.get('inhibitorrange',spec.get('sight',0)))
        if radius>0 and dist(pos,e['cell'])<=radius+2:
            return True
    return False


def _iron(s,own,foes,goal):
    """Target a real armoured grouping, never a speculative infantry boost."""
    if ((s.get('_doctrine') or {}).get('special')=='铁幕车'
            or (s.get('forces',{}).get('特遣分队') or {}).get('任务')=='铁幕车'):
        return
    ids=set(s.get('_wave_members',()))
    tanks=[u for u in own if u['id'] in ids and u['side']==0 and u['kind']==1 and not u.get('shared')
           and u.get('iron_curtain_frames')==0 and not u.get('bunker_id') and not profile(u['type']).air
           and profile(u['type']).roles & {'inf','armor'} and dist(u['cell'],goal)<=17]
    for u in sorted(tanks,key=lambda a:dist(a['cell'],goal)):
        p=u['cell']
        if not any(dist(p,e['cell'])<=12 and not e.get('shared') for e in foes):
            continue
        if any(a['kind']==0 and dist(p,a['cell'])<=3 for a in own):
            continue
        if sum(max(abs(x-y) for x,y in zip(p,a['cell']))<=1 for a in tanks)>=3:
            if not _denied(mo_rules()[IRON],p,foes):
                return p


def _strike(s,objects,foes,goal,busy):
    if not goal:
        return
    friendly=[u for u in objects if u['side'] in (0,1)]
    accepted=[p['type'] for p in s.get('superweapons',()) if p.get('ready')
              and p['type'].lower() in STRIKES|{IRON} and not manual_power_issue(p['type'])]
    if not accepted:
        return
    targets=[u for u in foes if u['kind']==3 and u['type'] in INDUSTRY and not u.get('shared')
             and dist(u['cell'],goal)<=18 and u['id'] not in busy]
    for name in sorted(accepted,key=lambda t:t.lower()!=IRON):
        key=name.lower()
        row=mo_rules()[key]
        if key==IRON:
            if point:=_iron(s,friendly,foes,goal):
                return dict(目的='给已接敌的主力装甲群加铁幕',指令=dict(op='superweapon',product=name,cell=list(point)))
            continue
        cost=max(0,-int(row.get('money.amount','0')))
        if cost and SuperBuild._funds(s)-s.get('_player_reserve',0)<cost:
            continue
        radius=float(row.get('range',9))+4
        candidates=[]
        for e in targets:
            pos=e['cell']
            if _denied(row,pos,foes):
                continue
            if any(dist(u['cell'],pos)<=radius or u.get('destination') and
                   not _safe(u['cell'],u['destination'],[(pos,radius)]) for u in friendly):
                continue
            if any(u['id'] in busy and dist(u['cell'],pos)<=radius for u in foes):
                continue
            if key=='harbingerspecial' and any(dist(u['cell'],pos)<=14 and
                    (GUNS.get(u['type'],(0,0))[1] or 'aa' in profile(u['type']).roles) for u in foes):
                continue
            near=sum(1 for u in targets if dist(u['cell'],pos)<=6)
            if near>=2 or e['type'] in GOALS:
                candidates.append((-near,dist(pos,goal),e['id'],pos))
        if candidates:
            text='主攻前打击可见超武或工业区，友军避让'
            if key=='greattempestspecial':
                text='大暴风延迟230帧，先打工业区，勿提前冲入'
            if key=='harbingerspecial':
                text='先驱炮艇压制主攻方向，额外花费3000'
            return dict(目的=text,指令=dict(op='superweapon',product=name,cell=list(min(candidates)[-1])))


def _shore(s,craft,goal,foes):
    """Traverse contiguous sampled water. Return only an explored dry beach."""
    survey=s.get('survey') or {}
    step=survey.get('stride')
    if step not in (1,2,4,8) or not 0<=s['frame']-survey.get('frame',s['frame'])<=240:
        return
    explored={tuple(v) for v in survey.get('explored',())}
    water=set()
    land=set()
    for r in survey.get('terrain',()):
        if len(r)<10 or tuple(r[:2]) not in explored or r[5] or r[6]:
            continue
        if r[9]:
            water.add(tuple(r[:2]))
        elif r[7] and r[8]:
            land.add(tuple(r[:2]))
    if not water or not land:
        return
    occupied=set()
    for u in s['objects']:
        if u.get('kind')==3 and u.get('cell') and u.get('hp',0)>0:
            occupied.update(building_cells(u))
            occupied.update(apron(u))
    land-=occupied
    start=craft['cell']
    origins={p for p in water if dist(start,p)<=step*1.5}
    if not origins:
        return
    visited=set(origins)
    todo=deque(origins)
    shore=set()
    while todo:
        x,y=todo.popleft()
        for c in ((x-step,y),(x+step,y),(x,y+step),(x,y-step)):
            if c in land:
                shore.add(c)
            elif c in water and c not in visited:
                todo.append(c)
                visited.add(c)
    zones=[]
    for u in foes:
        r=GUNS.get(u['type'],(0,))[0] if u['kind']==3 else 6
        if r:
            zones.append((u['cell'],r+3))
    sites=[p for p in shore if 9<=dist(p,goal)<=19 and _safe(p,p,zones)]
    return min(sites,key=lambda p:(dist(p,goal),dist(p,start),p),default=None)

def _landing(s,available,foes,goal):
    if not goal or not any(not e.get('shared') and e['kind']==3 and
                            e['type'] in INDUSTRY and dist(e['cell'],goal)<=18 for e in foes):
        return
    boats=[u for u in available if u['kind']==1 and u['type'] in CRAFT
           and manual_carrier(_rule(u)) and type(u.get('PassengerCount'))==int]
    for ship in sorted(boats,key=lambda u:(-u['PassengerCount'],u['id'])):
        beach=_shore(s,ship,goal,foes)
        if beach is None:
            continue
        gap=dist(ship['cell'],beach)
        if ship['PassengerCount']>0:
            if gap<=2:
                return dict(目的='已载员且抵达可登陆岸点，停稳卸客后重编',
                            指令=dict(op='unload',units=[ship['id']]))
            return dict(目的='已载员，先驶至已探明的侧翼岸点，到岸再卸客',
                        指令=dict(op='move',units=[ship['id']],cell=list(beach)))
        left=ship.get('TransportSpaceLeft')
        if type(left)!=int or left<2 or gap<12:
            continue
        if any(dist(ship['cell'],e['cell'])<=12 for e in foes):
            continue
        limit=int(_rule(ship).get('sizelimit',1))
        troops=[]
        for u in available:
            if (u['kind']!=0 or u.get('PassengerCount') or u['type']=='GHOST'
                    or not profile(u['type']).roles & {'inf','armor'}
                    or profile(u['type']).air or _rule(u).get('buildlimit')=='1'):
                continue
            d=dist(ship['cell'],u['cell'])
            size=int(_rule(u).get('size',1))
            if d<=9 and 0<size<=limit:
                troops.append((d,u['id'],size))
        selected=[]
        for _,uid,size in sorted(troops):
            if size<=left and len(selected)<6:
                left-=size
                selected.append(uid)
        if len(selected)>=2:
            return dict(目的='登船，确认载员后渡水，到岸再卸客',
                        指令=dict(op='enter',units=selected,target=ship['id']))


def _candidates(s,only=None):
    if not ready(s):
        return {}
    goal=s.get('_wave_target_cell') or ((s.get('_doctrine') or {}).get('area') or {}).get('center')
    objects=[u for u in s.get('objects',()) if u.get('cell') and (u.get('hp') or 0)>0
             and not u.get('constructing')]
    foes=[u for u in objects if u['side']==2]
    if not foes:
        return {}
    busy=set(s.get('_post_busy',()))|set(s.get('_wave_members',()))
    own=[u for u in objects if _free(u,busy)]
    result={}
    if only in (None,'超武配合') and (sw:=_strike(s,objects,foes,goal,busy)):
        result['超武配合']=sw
        if sw['指令']['product'].lower()!=IRON:
            busy.update(u['id'] for u in foes if dist(u['cell'],sw['指令']['cell'])<=14)
    if only in (None,'渗透') and (spy:=_spy(own,foes,busy)):
        result['渗透']=spy
    if only in (None,'登陆') and not result.get('超武配合'):
        if landing:=_landing(s,own,foes,goal):
            result['登陆']=landing
    return result


def opportunities(s):
    """Return model-visible proposals, never queue them automatically."""
    choices=_candidates(s)
    if choices and (grid:=_grid(s)):
        for key,item in list(choices.items()):
            order=item['指令']
            if 'cell' in order:
                view=grid.percent(order['cell'])
                if grid.raw(view)!=order['cell']:
                    choices.pop(key)
                else:
                    order['cell']=view
    return choices


def stale_reason(old,s,action):
    """Recheck an adopted proposal in raw game cells immediately before dispatch."""
    for label,item in old.get('forces',{}).get('协同机会',{}).items():
        suggested=item.get('指令',{})
        if suggested.get('op')!=action.get('op'):
            continue
        if suggested.get('product')!=action.get('product') or suggested.get('target')!=action.get('target'):
            continue
        if sorted(suggested.get('units',()))!=sorted(action.get('units',())):
            continue
        dest=suggested.get('cell')
        if dest and (grid:=_grid(old)):
            dest=grid.raw(dest)
        if dest!=action.get('cell'):
            continue
        if old.get('session')!=s.get('session') or old.get('house')!=s.get('house'):
            return '协同任务席位已变化'
        fresh=_candidates(s,label).get(label,{}).get('指令',{})
        if (not fresh or sorted(fresh.get('units',()))!=sorted(action.get('units',()))
                or any(fresh.get(k)!=action.get(k) for k in ('op','target','cell','product'))):
            return label+'机会已变化，按当前情报重选'
    return ''
