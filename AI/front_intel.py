"""Visible fronts for one local seat. No spawn positions or hidden ownership.

The area centre is a navigation reference, never an attack lock. Keep raw cells
out of the model brief. In older VERA snapshots only relation is available:
opponents on one front may belong to different players, and vice versa.
"""
from collections import Counter, defaultdict
from math import dist

from assault_roster import is_naval
from base_readiness import Situation
from battle_map import region
from defense_layout import GUNS
from economy import DOCKS
from production import title
from raid_target import TYPES
from super_build import GOALS
from unit_roles import profile

RADIUS=18
SITES=('yard','super','factory','tech','barracks','refinery','power')
SITE_KIND={t:k for k in SITES for t in TYPES.get(k,())}
SITE_KIND.update(dict.fromkeys(GOALS,'super'))
SITE_KIND.update(dict.fromkeys(DOCKS,'refinery'))
CORE={'yard','factory','barracks','refinery'}
LABELS={'yard':'基地群','factory':'工业区','tech':'科技区','barracks':'兵营区',
        'refinery':'采矿区','power':'供电区','gun':'防线','mobile':'机动群','super':'超武区'}
JOBS=('步','车','空','地防','防空','产线')
THREATS={'YURI','YURIPR','MIND','IVAN','DTRUCK','TANY','BORIS','ASSN','LIBRA','VIRUS'}


def _owner(u):
    for key in ('owner','house'):
        value=u.get(key)
        if type(value) is int and value>=0:
            return value
    return None


def _place(grid,cell):
    return region(grid.percent(cell)) if grid else '方位未知'


def _role(u):
    """Count fighting units, not trucks, animals or non-combat passengers."""
    t=u['type']
    if u['kind']==3:
        return SITE_KIND.get(t,'gun' if t in GUNS else '')
    if u['kind'] not in (0,1,2) or is_naval(t):
        return ''
    p=profile(t)
    if not p.roles.intersection(('inf','armor','siege','aa')) and t not in THREATS:
        return ''
    return 'mobile'


def _counts(units):
    c=Counter()
    for u in units:
        t=u['type']
        if u['kind']==3:
            if t in GUNS and u.get('Online',1):
                ground,air=GUNS[t][:2]
                c['地防']+=int(bool(ground))
                c['防空']+=int(bool(air))
            if SITE_KIND.get(t) in ('factory','barracks'):
                c['产线']+=1
            continue
        p=profile(t)
        if u.get('bunker_id'):
            c['地防']+=int(bool(p.roles & {'inf','armor','siege'}))
            c['防空']+=int('aa' in p.roles)
            continue
        c['空' if u['kind']==2 or p.air else '步' if u['kind']==0 else '车']+=1
        if 'aa' in p.roles:
            c['防空']+=1
        if 'siege' in p.roles and t!='TELE':
            c['攻城']+=1
    return +c


def _mobiles(c):
    return c['步']+c['车']+c['空']


def _clusters(rows,radius=RADIUS):
    """Partition by observed identity and locality. Do not chain two bases
    together just because there are infantry on the road between them.
    """
    unique=defaultdict(list)
    for u in rows:
        unique[_owner(u)].append(u)
    order={k:i for i,k in enumerate((*SITES,'gun','mobile'))}
    for group in unique.values():
        # Important buildings first, then actual mobile concentrations.
        cells=Counter((u['cell'][0]//9,u['cell'][1]//9) for u in group if u['kind']!=3)
        def key(u):
            x,y=u['cell']
            return (order[_role(u)],-cells[(x//9,y//9)] if u['kind']!=3 else 0,u['id'])
        remaining=sorted(group,key=key)
        while remaining:
            ref=remaining[0]
            group,other=[],[]
            for u in remaining:
                (group if dist(ref['cell'],u['cell'])<=radius else other).append(u)
            if ref['kind']!=3 and len(group)>1:
                mean=tuple(sum(u['cell'][k] for u in group)/len(group) for k in (0,1))
                ref=min(group,key=lambda u:(dist(mean,u['cell']),u['id']))
                group,other=[],[]
                for u in remaining:
                    (group if dist(ref['cell'],u['cell'])<=radius else other).append(u)
            yield ref,group
            remaining=other


def _summary(s,grid,forces):
    """Only a displayed lower bound. Legacy computer allies are split by
    position, never assigned to a player by an ID or faction heuristic."""
    sides=defaultdict(list)
    generic=[]
    human=(s.get('bot') or {}).get('human_house')
    for u in forces:
        own=_owner(u)
        if not u['side']:
            who='我方'
        elif u['side']==1:
            if u.get('computer_ally'):
                if own is None:
                    generic.append(u)
                    continue
                who='电脑盟#'+str(own)
            elif s.get('seat')=='ally' and (own is None or own==human):
                who='玩家盟友'
            else:
                who='盟军'+('#'+str(own) if own is not None else '可见合计')
        else:
            who='敌#'+str(own) if own is not None else '敌军可见合计'
        sides[who].append(u)
    for ref,rows in _clusters(generic,32):
        sides['电脑盟军·'+_place(grid,ref['cell'])].extend(rows)
    rows={}
    structures={}
    for label,group in sorted(sides.items()):
        c=_counts(group)
        rows[label]=[c[k] for k in JOBS]
        sites=Counter(SITE_KIND.get(u['type']) for u in group if u['kind']==3)
        structures[label]=[sites[k] for k in ('refinery','tech','super')]
    unknown=any(u['side'] in (1,2) and _owner(u) is None for u in forces)
    scope='视野和盟报下限，防空可能兼任'
    if unknown:
        scope+='，无席位号的按区域估计，不代表独立玩家'
    return {'范围':scope,'兵力_步车空_地防_防空_兵营车厂':rows,
            '已见矿场_科技_主副超武设施':structures}


def _contact_label(site,place,owner):
    return (f'敌#{owner}' if owner is not None else '')+place+LABELS[site]


def assess(s,book,grid,recent=()):
    """Return T1..T6 fronts ordered by immediate danger, support and openings.

    The recommendation is an explanation, not an order. Model and player can
    choose a different area. Shared or historic sightings authorize no ID lock.
    """
    forces=[u for u in s.get('objects',()) if u.get('side') in (0,1,2)
            and u.get('cell') and (u.get('hp') or 0)>0 and not u.get('constructing') and _role(u)]
    intel=_summary(s,grid,forces)
    base=Situation(s)
    if status:=base.report(grid):
        intel['基地态势']=status
    foes=[u for u in forces if u['side']==2]
    allies=[u for u in forces if u['side']==1]
    bases=[u for u in forces if u['side']!=2 and u['kind']==3 and _role(u) in CORE]
    own=[u for u in forces if u['side']==0 and u['kind']!=3 and not u.get('bunker_id')]
    ours=_counts(own)
    reserve=(s.get('forces') or {}).get('基地附近未编入主力')
    free=min(reserve,_mobiles(ours)) if type(reserve) is int else _mobiles(ours)
    # Historical buildings remain candidates for reconnaissance, never live
    # evidence of strength. A visible acquisition or loss invalidates them.
    present={u['id'] for u in s.get('objects',())}
    lost=[u for u in getattr(book,'contacts',{}).values() if u['id'] not in present
          and u.get('side')==2 and u.get('type') in SITE_KIND
          and 0<=s['frame']-u['last_seen']<=2700]
    fronts=[]
    for old,contacts in ((False,foes),(True,lost)):
        for ref,group in _clusters(contacts):
            pos=ref['cell']
            owner=_owner(ref)
            if old and any(dist(pos,row['area']['center'])<=RADIUS for _,row in fronts):
                continue
            local=[u for u in foes if dist(pos,u['cell'])<=RADIUS]
            c=_counts(local)
            kind=_role(ref)
            troops=_mobiles(c)
            # An approaching column threatens a base even if the base lies
            # just outside the circle centred on its back rank.
            risk={b['side'] for b in bases if dist(b['cell'],pos)<=RADIUS+16
                  and any(u['kind']!=3 and dist(b['cell'],u['cell'])<=16 for u in local)}
            if kind=='mobile' and not risk and len(group)<3:
                continue
            friend=_counts(u for u in allies if dist(u['cell'],pos)<=RADIUS+5)
            backup=_mobiles(friend)
            # Do not turn a lone rifleman in range of a defended base
            # into a call for the entire army to reverse course.
            defenders=backup+friend['地防']
            if 0 in risk:
                defenders+=sum(dist(pos,u['cell'])<=RADIUS for u in own)
            # Fifty riflemen cannot stop a bomber, and a gun across the base
            # cannot cover the refinery. Check actual range on this approach.
            ids={u['id'] for u in local}
            exposed=[a for a in base.alarms if a['gap'] and
                     any(e['id'] in ids for e in a['targets'])]
            relief=bool(exposed) and troops>0 and (troops>defenders or
                c['攻城'] and troops*2>=defenders or any(
                    a['role']=='aa' or a['gap']>=3 for a in exposed))
            if kind=='mobile' and not relief and len(group)<3:
                continue
            blocked=any(dist(pos,p)<=RADIUS for p in recent)
            first_hand=not old and not ref.get('shared')
            place=_place(grid,pos)
            label=_contact_label(kind,place,owner)
            area=dict(center=list(pos),radius=RADIUS,label=label)
            if owner is not None:
                area['owner']=owner
            exposure=troops+c['地防']*2
            strength=free+backup
            missing_aa=c['空']>=4 and 3*(ours['防空']+friend['防空'])<c['空']
            dangerous=missing_aa or exposure>strength
            if relief:
                tier=0
                why='我方基地受威胁' if exposed[0]['asset']['side']==0 else '援救盟军基地'
                why+='，'+exposed[0]['bearing']+'侧'+{'aa':'缺防空','armor':'缺反甲','inf':'缺反步'}[exposed[0]['role']]
                if dangerous:
                    why+='，守住通道等增援'
            elif old:
                tier=6
                why='上次发现，先侦察'
            elif blocked:
                tier=5
                why='上波遇阻，另寻入口'
            elif dangerous:
                tier=4
                why='防空不足' if missing_aa else '可见正面兵力占劣，避战补强'
            elif backup>=3 and (kind!='mobile' or troops>=backup):
                tier=1
                why='配合附近盟军'
            elif kind=='mobile':
                tier=2 if troops>=max(6,free//5) else 3
                why='截击离开据点的主力' if tier==2 else '游离小队，不宜全军追击'
            elif not c['地防'] and not troops:
                tier=2
                why='未见守军，可侦察侧袭'
            else:
                tier=2
                why='先处理机动守军' if troops else '先拆外围地防'
            if backup:
                c['附近盟兵']=backup
            if supers:=sum(u['type'] in GOALS for u in local):
                c['超武设施']=supers
                if not relief and not dangerous and not blocked and not old:
                    tier=1
                    why='有超武设施，充能未知'
            if owner is not None:
                others=sum(u['kind']!=3 and _owner(u) not in (None,owner) for u in local)
                if others:
                    c['其中其他敌席']=others
            if c['空'] and not c['车'] and not c['步'] and kind=='mobile' and not relief:
                why='空袭，优先拦截' if not missing_aa else '防空不足，勿派纯地面火力追机'
            current='可见' if first_hand else '需再探'
            report=[label,grid.percent(pos) if grid else list(pos),current,dict(c) or '未见守军']
            if blocked:
                report.append('近期受阻')
            # Use a contact ID only as a reference for other modules. A gun
            # or moving platoon need not exist in the building contact book.
            anchor=ref['id'] if ref['id'] in getattr(book,'contacts',{}) else None
            row={'id':anchor,'据点':report,'区':place,'area':area,'建议':why}
            if not old:
                core=Counter(u['type'] for u in local if u['kind']!=3)
                if core:
                    row['主力型号']={title(t) or t:n for t,n in core.most_common(2)}
            distance=min((dist(pos,b['cell']) for b in bases if not b['side']),default=0)
            # Prefer a decisive, reachable objective over the enemy's back
            # row of power plants, then compare the local defenders.
            value=kind not in ('yard','factory','barracks','tech','mobile','super')
            rank=(tier,not first_hand,value,exposure-backup,distance,ref['id'])
            fronts.append((rank,row))
    # Include alternative opponents before second objectives from one house.
    fronts.sort(key=lambda x:x[0])
    result={}
    seen=set()
    for repeat in (False,True):
        for rank,row in fronts:
            area=row['area']
            group=area.get('owner',row['区'] if grid else tuple(area['center']))
            if not repeat and group in seen and rank[0]!=0:
                continue
            if any(entry is row for entry in result.values()):
                continue
            result['T'+str(len(result)+1)]=row
            seen.add(group)
            if len(result)>=6:
                break
        if len(result)>=6:
            break
    if result:
        intel['建议']='T1 '+result['T1']['建议']
    return result,intel
