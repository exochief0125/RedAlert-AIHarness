"""Visible base perimeter and short reserve sorties. No omniscient contacts."""
from collections import Counter
from functools import lru_cache
from math import dist

from assault_roster import is_naval
from battle_map import region
from defense_layout import _sector, GUNS
from economy import DOCKS
from factory_space import apron, building_cells
from player_tools import ready
from raid_target import TYPES
from unit_roles import profile
from upgrade_slots import mo_rules

ASSETS={t:label for key,label in [('yard','建造厂'),('factory','战车厂'),('barracks','兵营'),
         ('tech','科技'),('power','电力')] for t in TYPES[key]}
ASSETS.update(dict.fromkeys(DOCKS,'矿场'))
LABEL={'aa':'防空','armor':'反甲','inf':'反步','siege':'远射'}
INCOMING={'aa':'空','armor':'车','inf':'步'}
SPECIAL={'YURI','YURIPR','MIND','IVAN','DTRUCK','TANY','BORIS','ASSN','LIBRA','VIRUS'}
ROLES={'inf','armor','aa','siege'}


@lru_cache(maxsize=512)
def bunker(t):
    return mo_rules().get(t.lower(),{}).get('bunker')=='yes'


def _valid(u):
    return (u.get('side') in (0,1,2) and u.get('cell') and (u.get('hp') or 0)>0
            and not u.get('constructing'))


def _number(value):
    try:
        return max(0,float(value))
    except (TypeError, ValueError):
        return 0


@lru_cache(maxsize=512)
def _ranges(t):
    """Estimate independent weapon reach, excluding scanner and dummy rounds.
    This is a geometric estimate. The simulation determines line of fire.
    """
    if t in GUNS:
        return GUNS[t]
    rules=mo_rules()
    row=rules.get(t.lower(),{})
    ground=air=0
    for key,w in row.items():
        if key not in ('primary','secondary') and not (key.startswith('weapon') and key[6:].isdigit()):
            continue
        weapon=rules.get(w,{})
        if _number(weapon.get('damage'))<=1:
            continue
        shot=rules.get(weapon.get('projectile'),{})
        r=_number(weapon.get('range'))
        if shot.get('aa')=='yes':
            air=max(air,r)
        if shot.get('ag')!='no':
            ground=max(ground,r)
    return ground,air,0


def _attack_kind(u):
    if u['kind'] not in (0,1,2) or is_naval(u['type']):
        return None
    p=profile(u['type'])
    if not p.roles & ROLES and u['type'] not in SPECIAL:
        return None
    return 'aa' if p.air or u['kind']==2 else 'inf' if u['kind']==0 else 'armor'


def _defenders(friends):
    """Use a tank only once, in the emplacement or in the field."""
    installed={u['bunker_occupant']:u for u in friends if u.get('bunker_occupant') and bunker(u['type'])}
    occupied=Counter()
    guns=[]
    disabled=0
    bonus=_number(mo_rules().get('combatdamage',{}).get('bunkerweaponrangebonus'))
    for u in friends:
        t=u['type']
        fixed=u['kind']==3
        if fixed and bunker(t):
            if not u['side']:
                key='已驻' if u.get('bunker_occupant') else '空' if u.get('bunker_open') else (
                    '对接中' if 'bunker_occupant' in u else '未知')
                occupied[key]+=1
            continue
        if fixed and t not in GUNS:
            continue
        if not fixed and (not _attack_kind(u) or u.get('Ammo')==0 or u.get('Transport')
                          or (u.get('moving') and not u.get('TargetInRange'))):
            continue
        if not u.get('Online',1):
            if fixed and not u['side']:
                disabled+=1
            continue
        ground,air,minimum=_ranges(t)
        if not fixed:
            p=profile(t)
            if 'aa' not in p.roles:
                air=0
            if not p.roles & {'inf','armor','siege'}:
                ground=0
        tower=installed.get(u['id'])
        if tower or u.get('bunker_id'):
            ground=ground+bonus if ground else 0
            air=air+bonus if air else 0
        if not ground and not air:
            continue
        guns.append((u,(tower or u)['cell'],ground,air,minimum))
    return guns,occupied,disabled


class Situation:
    """One computation per assessment. A defender cannot cover two raids at once."""
    def __init__(self,s):
        self.factories=s.get('factories') or {}
        objects=[u for u in s.get('objects',()) if _valid(u)]
        friends=[u for u in objects if u['side']!=2]
        self.assets=[u for u in friends if u['kind']==3 and u['type'] in ASSETS]
        self.guns,self.occupancy,self.offline=_defenders(friends)
        self.posts=set()
        self.alarms=[]
        self.gaps=set()
        if not self.assets:
            return
        yards=[a for a in self.assets if a['type'] in TYPES['yard']]
        areas={}
        for enemy in objects:
            if enemy['side']!=2 or not (kind:=_attack_kind(enemy)):
                continue
            p=enemy['cell']
            a=min(self.assets,key=lambda a:dist(a['cell'],p))
            d=dist(a['cell'],p)
            if d>16:
                continue
            y=min((y for y in yards if y['side']==a['side'] and y.get('owner')==a.get('owner')
                   and dist(y['cell'],a['cell'])<=22),default=a,key=lambda y:dist(y['cell'],a['cell']))
            key=y['id'],_sector(y['cell'],p),kind
            if key not in areas:
                areas[key]={'asset':a,'bearing':key[1],'role':kind,'targets':[],'dist':d,
                            'defenders':set(),'enemy':enemy}
            area=areas[key]
            if d<area['dist']:
                area.update(asset=a,dist=d,enemy=enemy)
            area['targets'].append(enemy)
        ordered=sorted(areas.values(),key=lambda a:(a['dist']>8,a['asset']['side'],a['dist'],
                       -len(a['targets']),a['enemy']['id']))
        for area in ordered:
            role=area['role']
            targets=area['targets']
            possible=[]
            for u,site,ground,air,minimum in self.guns:
                radius=air if role=='aa' else ground
                if not radius or u['id'] in self.posts:
                    continue
                if u['kind']!=3 and role not in profile(u['type']).roles:
                    continue
                # Match one shooter to one enemy in reach. A dozen guns
                # that can only hit the leading tank do not cover its flank.
                reaches=[e['id'] for e in targets if minimum<=dist(site,e['cell'])<=radius]
                if reaches:
                    possible.append((len(reaches),u['kind']!=3,u['id'],reaches))
            covered=set()
            for _,_,uid,reaches in sorted(possible):
                enemy=next((i for i in reaches if i not in covered),None)
                if enemy is not None:
                    area['defenders'].add(uid)
                    self.posts.add(uid)
                    covered.add(enemy)
            area['gap']=len(targets)-len(area['defenders'])
            if area['gap']:
                gap=[e for e in targets if e['id'] not in covered]
                self.gaps.update(e['id'] for e in gap)
                area['enemy']=min(gap,key=lambda e:dist(area['asset']['cell'],e['cell']))
            self.alarms.append(area)
        self.alarms.sort(key=lambda a:(not a['gap'],a['dist']>8,a['asset']['side'],-a['gap'],a['dist']))

    def report(self,grid=None):
        info={}
        if self.occupancy:
            info['坦克堡']=dict(self.occupancy)
        if self.offline:
            info['离线炮塔']=self.offline
        damage=[]
        lines={}
        for a in self.assets:
            if a['side']:
                continue
            if a['hp']*2<(a.get('max') or 1):
                damage.append(_place(a,grid))
            line=('Vehicle' if a['type'] in TYPES['factory'] else
                  'Infantry' if a['type'] in TYPES['barracks'] else None)
            if line:
                lines.setdefault(line,[]).append(a)
        if damage:
            info['重损设施']=damage[:3]
        for line,buildings in lines.items():
            q=self.factories.get(line) or {}
            label='车辆' if line=='Vehicle' else '步兵'
            if not any(b.get('Online',1) for b in buildings):
                info.setdefault('产线状况',{})[label]='设施均离线'
            elif q.get('paused'):
                info.setdefault('产线状况',{})[label]='暂停'
            elif q.get('ready'):
                info.setdefault('产线状况',{})[label]='已完工检查出口'
            elif not q.get('type'):
                info.setdefault('产线状况',{})[label]='空闲'
        if self.alarms:
            info['受压_区域设施来向敌兵估计可应对火力']=[
                [_place(a['asset'],grid),a['bearing'],INCOMING[a['role']],len(a['targets']),len(a['defenders'])]
                for a in self.alarms[:4]]
        exposed=[]
        for a in self.assets:
            if a['side'] or ASSETS[a['type']] not in ('矿场','战车厂','建造厂'):
                continue
            cover=set()
            for u,site,ground,air,minimum in self.guns:
                if u['kind']!=3 and not u.get('bunker_id'):
                    continue
                d=dist(site,a['cell'])
                if minimum<=d<=ground and ground:
                    cover.add('地')
                if minimum<=d<=air and air:
                    cover.add('空')
            if len(cover)<2:
                label=_place(a,grid)+'缺'+('地' if '空' in cover else '空' if cover else '地空')
                if label not in exposed:
                    exposed.append(label)
        if exposed:
            info['固定火力盲区']=exposed[:4]
        return info


def _place(a,grid):
    who='我' if not a['side'] else '盟'
    label=region(grid.percent(a['cell'])) if grid else ''
    return who+label+ASSETS[a['type']]


def counters(roles,plan,funds):
    """Live, purchasable alternatives for the commander's next lot."""
    out={}
    for role in dict.fromkeys(roles):
        options=[]
        for t,line in plan.options.items():
            p=profile(t)
            if (role not in p.roles or plan.prices[t]*5>funds or line in plan.paused
                    or (role=='siege' and t=='TELE') or p.air or is_naval(t)):
                continue
            options.append((plan.stock[t]>plan.own[t],-p.tier,plan.stock[t],plan.prices[t],t))
        if options:
            out[LABEL[role]]=[item[-1] for item in sorted(options)[:2]]
        if len(out)>=3:
            break
    return out

def _idle(u):
    p=profile(u['type'])
    return (u['side']==0 and u['kind'] in (0,1) and not u.get('shared') and not p.air
            and p.roles & {'inf','aa','armor'} and 'special' not in p.roles and not is_naval(u['type'])
            and u['type'] not in ('GHOST','TELE','SCAR','HTK') and not u.get('deployed')
            and not u.get('mind_controlled') and not u.get('MindControlled')
            and not u.get('moving') and not u.get('target') and not u.get('TargetInRange')
            and u.get('mission') in (0,5,11,13) and u.get('Ammo')!=0
            and u['hp']*2>=(u.get('max') or 1)
            and not u.get('PassengerCount') and not u.get('Transport') and not u.get('bunker_id')
            and (not u.get('destination') or dist(u['cell'],u['destination'])<=2))


def _station(s,area):
    """Intercept on our side of the approach. Never send ground AA onto water."""
    src=area['asset']['cell']
    dst=area['enemy']['cell']
    survey=s.get('survey') or {}
    d=dist(src,dst)
    near=tuple(x+(y-x)*min(.75,7/max(1,d)) for x,y in zip(src,dst))
    if 0<=s['frame']-survey.get('frame',s['frame'])<=240:
        explored={tuple(p) for p in survey['explored']} if 'explored' in survey else None
        points=[r[:2] for r in survey.get('terrain',()) if len(r)>=9 and r[7] and r[8]
                and not r[5] and not r[6] and dist(r[:2],src)<=10 and dist(r[:2],near)<=6
                and (explored is None or tuple(r[:2]) in explored)]
        if points:
            blocked=set()
            for u in s['objects']:
                if u.get('kind')==3 and _valid(u) and dist(u['cell'],src)<=20:
                    blocked.update(building_cells(u))
                    blocked.update(apron(u))
            best=min((p for p in points if tuple(p) not in blocked),
                     key=lambda p:dist(p,near),default=None)
            if best is not None:
                return list(best)
    # A confirmed ground contact on a nearby land cell is a safe short
    # fallback. Otherwise no suitable staging cell has been observed.
    if area['role']!='aa' and d<=10 and not is_naval(area['enemy']['type']):
        return list(dst)
    return None


class SectorGuard:
    """Small reserve groups only. Fixed and moving defenses remain distinct."""
    def __init__(self):
        self.seat=None
        self.frame=-1
        self.next_scan=0
        self.moves={}
        self.cooldown={}

    @property
    def reserved(self):
        return set(self.moves)

    def summary(self):
        return dict(Counter(m['label'] for m in self.moves.values()))

    def observe(self,s):
        key=s.get('session'),s.get('house')
        now=s['frame']
        if key!=self.seat or now<self.frame:
            self.__init__()
        self.seat,self.frame=key,now
        if not ready(s):
            self.moves.clear()
            return
        if self.moves:
            live={u['id']:u for u in s['objects'] if _valid(u)}
            for i,m in list(self.moves.items()):
                actor=live.get(i,{})
                a=live.get(m['asset'],{})
                e=live.get(m['enemy'],{})
                if (actor.get('side')!=0 or actor.get('shared') or actor.get('bunker_id')
                        or now-m['sent']>=192 or a.get('side') not in (0,1)
                        or e.get('side')!=2 or dist(a['cell'],e['cell'])>18):
                    self.moves.pop(i)
        self.cooldown={k:end for k,end in self.cooldown.items() if end>now}

    def receipt(self,orders,ack,frame):
        status=ack.get('statuses') or []
        for n,a in enumerate(orders):
            if a.get('op')!='attack_move' or n<len(status) and status[n]=='Ok':
                continue
            for i in a['units']:
                m=self.moves.get(i)
                if m and m['sent']==frame and a.get('cell')==m['point']:
                    self.moves.pop(i)
                    self.cooldown[i]=frame+120

    def advance(self,s,protected=(),orders=(),limit=2):
        if self.frame!=s['frame'] or self.seat!=(s.get('session'),s.get('house')):
            self.observe(s)
        busy=set(protected)|{i for a in orders for i in a.get('units',())}
        for i in busy.intersection(self.moves):
            self.moves.pop(i)
        if not ready(s) or self.frame<self.next_scan or limit<=0 or len(orders)>=32:
            return []
        self.next_scan=self.frame+40
        view=Situation(s)
        if not view.gaps:
            return []
        busy.update(self.moves)
        busy.update(self.cooldown)
        busy.update(view.posts)
        busy.update(u['bunker_occupant'] for u in s['objects'] if u.get('bunker_occupant'))
        free={u['id']:u for u in s['objects'] if u['id'] not in busy and _valid(u) and _idle(u)}
        out=[]
        pending=Counter(a['role'] for a in view.alarms if a['gap'])
        for area in view.alarms:
            if not free or not area['gap'] or len(out)>=min(2,limit,32-len(orders)):
                break
            a=area['asset']
            role=area['role']
            pending[role]-=1
            active={e['id'] for e in area['targets']}
            if any(m['enemy'] in active for m in self.moves.values()):
                continue
            point=_station(s,area)
            if point is None:
                continue
            options=[]
            for i,u in free.items():
                d=dist(u['cell'],point)
                if (role in profile(u['type']).roles and 2<d<=(18 if a['side'] else 28)
                        and dist(u['cell'],a['cell'])<=28):
                    other=sum(pending[r] for r in profile(u['type']).roles if r!=role)
                    options.append((other,d,i))
            amount=min(8,area['gap']+1)
            group=[i for _,_,i in sorted(options)[:amount]]
            if not group:
                continue
            for i in group:
                free.pop(i)
                self.moves[i]=dict(sent=self.frame,point=point,asset=a['id'],enemy=area['enemy']['id'],
                                   label=_place(a,None)+area['bearing']+LABEL[role])
            out.append(dict(op='attack_move',units=group,cell=point))
        return out
