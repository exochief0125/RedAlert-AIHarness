"""Short, seat-visible interceptions of artillery, aircraft, heroes and armour."""
from collections import Counter
from functools import lru_cache
from math import dist

from assault_roster import is_naval
from base_readiness import ASSETS, _ranges
from defense_layout import GUNS
from siege_supply import siege_range
from unit_roles import profile
from upgrade_slots import mo_rules


BANDS=('none','flak','plate','light','medium','heavy','wood','steel','concrete','special_1','special_2')
MAX_GUARDS=8
MAX_ANTITANK=4


def _ratio(warhead,armor):
    """Resolve the target's MO armor aliases before using the base Verses band."""
    for _ in range(10):
        if not armor:
            break
        factor=warhead.get('versus.'+armor)
        if factor is None and armor in BANDS:
            bands=warhead.get('verses','').split(',')
            index=BANDS.index(armor)
            factor=bands[index] if index<len(bands) else '0'
        if factor is not None:
            v=factor.strip()
            return float(v.rstrip('%'))/(100 if v.endswith('%') else 1)
        armor=mo_rules().get('armortypes',{}).get(armor)
    return 0


@lru_cache(maxsize=2048)
def _weapon(code,target,air,infantry):
    """Current mobile weapon only. Do not count loaded IFVs or deployed variants."""
    p=profile(code)
    if ('aa' if air else 'inf' if infantry else 'armor') not in p.roles:
        return None
    rules=mo_rules()
    row=rules.get(code.lower(),{})
    armor=rules.get(target.lower(),{}).get('armor')
    for slot in ('primary','secondary','weapon1','weapon2'):
        name=row.get(slot,'')
        if not name or name.endswith('scanner') or name.endswith('dep'):
            continue
        weapon=rules.get(name,{})
        shot=rules.get(weapon.get('projectile'),{})
        if (weapon.get('neveruse')=='yes' or (shot.get('aa')!='yes' if air else shot.get('ag')=='no')):
            continue
        try:
            damage=float(weapon.get('damage',0))
            reach=float(weapon.get('range',0))
            minimum=float(weapon.get('minimumrange',0))
            ratio=_ratio(rules.get(weapon.get('warhead'),{}),armor)
        except (ValueError,TypeError):
            continue
        if damage>1 and ratio>=.15 and 2<reach<=32:
            return minimum,reach,damage*ratio
    return None


@lru_cache(maxsize=512)
def _threat(code,kind):
    rules=mo_rules()
    row=rules.get(code.lower(),{})
    if (not row or row.get('spawned')=='yes' or row.get('category') in ('airlift','civilian')
            or row.get('selectable')=='no'):
        return None
    p=profile(code)
    # A missile spawner such as V3 has a nominal launcher damage of one.
    reach=siege_range(code)
    if kind==2 or p.air:
        if not p.roles.intersection(('inf','armor','siege')) or not _ranges(code)[0] and not reach:
            return None
        return '防空',max(17,reach+4)
    if reach>=9:
        return '截炮',min(29,reach+5)
    if (row.get('category')=='vip' or row.get('buildlimit')=='1') and _ranges(code)[0]>1:
        return '拦英雄',min(18,_ranges(code)[0]+8)
    if reach>=7:
        return '反攻坚',reach+5
    if (kind==1 and not is_naval(code) and p.roles.intersection(('armor','inf'))
            and p.roles.isdisjoint(('miner','scout','support','special'))):
        ground=_ranges(code)[0]
        if 2<ground<=10:
            # Approach warning for a group. Lone vehicles must already be
            # close enough to threaten an asset before we divert defenders.
            return '反装甲',min(12,ground+4)


def _valid(u):
    return (u and u.get('cell') and u.get('type') and (u.get('hp') or 0)>0 and
            not u.get('shared') and not u.get('constructing') and not u.get('Transport'))


def _free(u):
    p=profile(u['type'])
    return (u['kind'] in (0,1) and not p.air and not is_naval(u['type'])
            and not p.roles.intersection(('special','miner','scout','support'))
            and not u.get('PassengerCount') and not u.get('bunker_id') and not u.get('deployed')
            and not u.get('mind_controlled') and not u.get('MindControlled')
            and not u.get('moving') and not u.get('target') and not u.get('TargetInRange')
            and u.get('mission',5) in (0,5,11,13) and u.get('Ammo')!=0 and not u.get('can_heal')
            and u.get('Online',1)!=0 and u['hp']*2>=(u.get('max') or u['hp'])
            and (not u.get('destination') or dist(u['destination'],u['cell'])<=2))


class CounterBattery:
    """Reserve a small detachment only while its observed threat remains nearby."""
    def __init__(self):
        self.seat=None
        self.frame=-1
        self.next_scan=0
        self.guards={}
        self.rest={}
        self.breakoff={}

    @property
    def reserved(self):
        return set(self.guards)

    def summary(self):
        return dict(Counter(m['task'] for m in self.guards.values()))

    def observe(self,s):
        now=s['frame']
        key=s.get('session'),s.get('house')
        if key!=self.seat or now<self.frame or s.get('locked') or s.get('defeated'):
            self.__init__()
        self.seat,self.frame=key,now
        self.breakoff.clear()
        self.rest={i:end for i,end in self.rest.items() if end>now}
        if not self.guards:
            return
        live={u['id']:u for u in s['objects'] if _valid(u)}
        for i,m in list(self.guards.items()):
            actor=live.get(i)
            enemy=live.get(m['target'])
            if (not actor or actor['side']!=0 or actor['type']!=m['unit'] or actor.get('bunker_id')
                    or actor.get('target') not in (None,0,m['target']) or not enemy
                    or enemy['side']!=2 or enemy['type']!=m['enemy']):
                self.guards.pop(i)
                continue
            over=dist(m['origin'],enemy['cell'])>m['radius']+3
            stalled=now-m['sent']>=240 and not actor.get('TargetInRange')
            if over or stalled or now-m['sent']>=360 or actor.get('Ammo')==0:
                if (over or stalled) and actor.get('target')==m['target'] and actor.get('moving'):
                    self.breakoff[i]=m['target']
                self.guards.pop(i)
                self.rest[i]=now+96

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses') or []
        for n,a in enumerate(orders):
            if a.get('op')!='attack' or n<len(statuses) and statuses[n]=='Ok':
                continue
            for i in a.get('units',()):
                m=self.guards.get(i)
                if m and m['sent']==frame and m['target']==a.get('target'):
                    self.guards.pop(i)
                    self.rest[i]=frame+80

    def advance(self,s,homes,busy,limit):
        if self.frame!=s['frame'] or self.seat!=(s.get('session'),s.get('house')):
            self.observe(s)
        if limit<=0 or not homes or s.get('locked') or s.get('defeated'):
            return []
        taken=set(busy)|self.reserved
        stop=sorted(self.breakoff.keys()-taken)
        self.breakoff.clear()
        out=[dict(op='stop',units=stop)] if stop else []
        if len(out)>=limit or self.frame<self.next_scan or len(self.guards)>=MAX_GUARDS:
            return out
        self.next_scan=self.frame+32
        own=[u for u in s['objects'] if u.get('side')==0 and _valid(u)]
        assets=[u['cell'] for u in own if u['kind']==3 and (u['type'] in ASSETS or u['type'] in GUNS)
                and any(dist(h,u['cell'])<=20 for h in homes)] or list(homes)
        targets=[]
        for e in s['objects']:
            if e.get('side')!=2 or e.get('kind') not in (0,1,2) or not _valid(e):
                continue
            if e['id'] in taken:
                continue
            spec=_threat(e['type'],e['kind'])
            if not spec:
                continue
            task,radius=spec
            d,origin=min((dist(e['cell'],a),a) for a in assets)
            if d>radius or min(dist(e['cell'],h) for h in homes)>36:
                continue
            # Keep the air reserve below, but do not spend every dual-use
            # missile on distant aircraft as tanks reach the perimeter.
            breach=task=='反装甲' and d<=_ranges(e['type'])[0]
            score=(0 if breach else 1 if task=='截炮' else 2,d/radius,e['hp'],e['id'])
            targets.append((score,e,origin,task,radius))
        if not targets:
            return out
        armour={e['id']:e for _,e,_,task,_ in targets if task=='反装甲'}
        taken.update(self.rest)
        taken.update(u['bunker_occupant'] for u in own if u.get('bunker_occupant'))
        free={u['id']:u for u in own if u['id'] not in taken and _free(u)
              and any(dist(h,u['cell'])<=28 for h in homes)}
        assigned=Counter(m['target'] for m in self.guards.values())
        antitank=sum(m['task']=='反装甲' for m in self.guards.values())
        assigned.update(u['target'] for u in own if u['kind']!=3 and u.get('target')
                        and u['id'] not in self.guards and u.get('TargetInRange')
                        and (u['target'] not in armour or
                             _weapon(u['type'],armour[u['target']]['type'],False,False)))
        # A dual-use missile squad may be the only answer to an air raid.
        # Keep a few compatible shooters for that raid before selecting tanks.
        aa=set()
        air_target=None
        for _,e,_,task,_ in sorted(targets):
            if task!='防空' or assigned[e['id']]>=3:
                continue
            nearby=[]
            for i,u in free.items():
                gun=_weapon(u['type'],e['type'],True,False)
                d=dist(u['cell'],e['cell'])
                if gun and gun[0]<=d<=gun[1]+25:
                    nearby.append((max(0,d-gun[1]),d,i))
            aa={i for _,_,i in sorted(nearby)[:3-assigned[e['id']]]}
            if aa:
                air_target=e['id']
                break
        # An AA reservation needs a free command as well as free shooters.
        ranked=sorted(targets)
        if air_target and limit-len(out)>1:
            n=next(i for i,t in enumerate(ranked) if t[1]['id']==air_target)
            if n>1:
                ranked.insert(1,ranked.pop(n))
        for _,e,origin,task,radius in ranked:
            if not free or len(out)>=min(3,limit) or len(self.guards)>=MAX_GUARDS:
                break
            amount=min((4 if e['hp']>=900 else 3)-assigned[e['id']],MAX_GUARDS-len(self.guards))
            if task=='反装甲':
                if (dist(origin,e['cell'])>_ranges(e['type'])[0]+1 and not any(
                        other['id']!=e['id'] and dist(other['cell'],e['cell'])<=9
                        for other in armour.values())):
                    continue
                # Leave room for incoming aircraft and long-range threats.
                amount=min(2-assigned[e['id']],MAX_ANTITANK-antitank,amount)
            if amount<=0:
                continue
            choices=[]
            for i,u in free.items():
                if task!='防空' and i in aa:
                    continue
                gun=_weapon(u['type'],e['type'],task=='防空',e['kind']==0)
                if not gun:
                    continue
                minimum,reach,power=gun
                d=dist(u['cell'],e['cell'])
                gap=max(0,d-reach)
                if (d<minimum or gap>(25 if task=='防空' else 18)
                        or gap and is_naval(e['type'])):
                    continue
                choices.append((gap>0,gap,u.get('WeaponReady')==0,-power,d,i))
            ids=[row[-1] for row in sorted(choices)[:amount]]
            # Do not send a lone short-range defender out after a distant launcher.
            if not ids or (len(ids)==1 and not assigned[e['id']] and min(choices)[1]>9):
                continue
            for i in ids:
                u=free.pop(i)
                self.guards[i]=dict(task=task,unit=u['type'],sent=self.frame,origin=tuple(origin),
                                    radius=radius,enemy=e['type'],target=e['id'])
            if task=='反装甲':
                antitank+=len(ids)
            out.append(dict(op='attack',units=ids,target=e['id']))
        return out
