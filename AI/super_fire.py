"""Use charged single-click powers from the same live seat mailbox as the army."""
from math import dist
import re

from capabilities import manual_power_issue
from defense_layout import GUNS
from factory_space import building_cells
from oil_claim import _safe
from operation_options import STRIKES, IRON, INDUSTRY, _denied, _iron
from player_tools import ready
from raid_target import TYPES, eligible_structure
from super_build import GOALS, SuperBuild
from soviet_support import SUPPORT,WALL,nuclear_edge,shield,support
from unit_roles import profile
from upgrade_slots import mo_rules


BLAST=STRIKES|{'techmissilespecial'}
DOMINATOR='psychicdominatorspecial'
POST='risenmonolithspecial'
CLONES='libraclonespecial'
MAGNET='magnetshiftspecial'
AURA={'rageinductorspecial','chronoboostspecial'}
RECON={'spyplanespecial','reconsortiespecial','spysatspecial','ravenspecial'}
MANAGED=BLAST|AURA|SUPPORT|{IRON,POST,CLONES,MAGNET}
AIRFIELDS={'GAAIRC','GAHPAD','NAAIR','YAAIRF','NASAIR'}
RESERVE_TARGETS=TYPES['refinery']|{'NARADR','NANRCT','YAPSIS','CANRCT'}
SW=r'(?:超武|超级武器|核弹|闪电风暴|天气风暴|心灵支配|心灵控制器|铁幕|大暴风)'
PAUSE=re.compile(r'(?:别|不要|不许|暂停|停止|保留|留着|禁用|先不|不用).{0,8}'+SW+'|'+SW+r'.{0,5}(?:别放|不要放|先不|留着|暂停|停用|不用)')
RESUME=re.compile(r'(?:可以|允许|恢复|开启|启用|使用|发射|快放|放|打出|用).{0,5}'+SW+'|'+SW+r'.{0,5}(?:可以|恢复|发射|打出去|放吧|开火|启用)')


def recon_available(s,key,pos):
    """Same seat-only eligibility for the power and the backup aircraft."""
    if (key not in RECON or manual_power_issue(key)
            or (key,tuple(pos)) in s.get('_recon_rejected',())):
        return False
    rule=mo_rules().get(key)
    if (not rule or rule.get('spyplane.mission')=='attack'
            or rule.get('sw.fireintoshroud') in ('no','false','0')):
        return False
    # YAPSIS also grants Vision. Only the Raven is explicitly permitted
    # into the shroud and delivers a mobile scout in the shipped rules.
    if key=='ravenspecial' and not (rule.get('type')=='unitdelivery'
            and rule.get('deliver.types')=='mothra'
            and rule.get('sw.fireintoshroud') in ('yes','true','1')):
        return False
    power=s.get('power')
    if power and power[0]<power[1] and rule.get('ispowered') in ('yes','true'):
        return False
    return not _denied(rule,pos,(e for e in s['objects'] if e.get('side')==2
             and e.get('type') and e.get('cell') and (e.get('hp') or 0)>0))


def _land(s,objects,targets,rule,foes,avoid,impacts,drop=False):
    """A Risen Monolith is a physical post. Never deliver it onto the factory."""
    survey=s.get('survey') or {}
    if not 0<=s['frame']-survey.get('frame',-9999)<=240:
        return
    occupied=set()
    for u in objects:
        if u['kind']==3:
            occupied.update(building_cells(u))
        else:
            occupied.add(tuple(u['cell']))
        if u.get('destination'):
            occupied.add(tuple(u['destination']))
    free=[p[:2] for p in survey.get('terrain',()) if len(p)>9 and p[7] and p[8]
          and not (p[4] or p[5] or p[6] or p[9]) and tuple(p[:2]) not in occupied]
    sites=[]
    for e in targets:
        for p in free:
            d=dist(p,e['cell'])
            if (4<=d<=9 and not any(dist(p,u['cell'])<=4 for u in avoid)
                    and not any(dist(p,c)<=r for _,c,r in impacts)
                    and not _denied(rule,p,foes)):
                if drop and any(dist(p,u['cell'])<=6 or (dist(p,u['cell'])<=14 and
                        (GUNS.get(u['type'],(0,0))[1] or 'aa' in profile(u['type']).roles)) for u in foes):
                    continue
                sites.append((abs(d-8),p))
        if sites:
            return list(min(sites)[1])


def _boost(key,rule,own,foes,members):
    """Rage and Chronoboost buff friendly units. An enemy yard is never the aim."""
    squad=[u for u in own if u['side']==0 and not u.get('shared') and u['kind'] in (0,1)
           and (u['kind']==1 or key=='rageinductorspecial') and not u.get('Transport')
           and not u.get('bunker_id') and not profile(u['type']).air
           and profile(u['type']).roles & {'armor','siege','inf'}
           and (u['id'] in members or u.get('target') or u.get('TargetInRange'))]
    for u in sorted(squad,key=lambda x:(not x.get('TargetInRange'),x['id'])):
        p=u['cell']
        if not any(dist(e['cell'],p)<=13 and not e.get('shared') for e in foes):
            continue
        if sum(dist(p,w['cell'])<=4 for w in squad)>=3 and not _denied(rule,p,foes):
            return list(p)


def _danger(objects,orders):
    """Include visible allies, buildings, intended paths and orders from this batch."""
    by_id={u['id']:u for u in objects}
    for u in objects:
        if u['side'] in (0,1):
            p=u['cell']
            yield p,u.get('destination') or p
    for a in orders:
        if a['op'] not in ('move','attack','attack_move','guard','enter','capture','plant_c4',
                           'force_attack','harvest','place','plan_waypoint'):
            continue
        p=a.get('cell') or by_id.get(a.get('target'),{}).get('cell')
        if p:
            if a['op']=='place':
                yield p,p
            for uid in a.get('units',()):
                if uid in by_id:
                    yield by_id[uid]['cell'],p


def _rank(e,industry,aim,prefer):
    t=e['type']
    weight=6 if t in GOALS else 5 if t in TYPES['yard'] else 4 if t in TYPES['factory'] else 2
    p=e['cell']
    near=sum(dist(p,u['cell'])<=7 for u in industry)
    d=dist(p,aim) if aim else 0
    return (p!=prefer,-weight-min(near,4)-(2 if aim and d<=18 else 0),d,e['id'])


def _dominator_sites(s,targets,roofs,friend,history,preferred):
    """A full-health survivor of a confirmed shot needs ground follow-up.
    A new structure on the same foundation is a new target."""
    if not history:
        return targets
    aim=s.get('_wave_target_cell')
    ids=set(s.get('_wave_members',()))
    column=[u['cell'] for u in friend if u['id'] in ids and u['side']==0
            and u['kind'] in (0,1) and not u.get('shared') and u.get('hp')
            and u.get('mission',5) is not None and not u.get('Transport') and not u.get('bunker_id')
            and not profile(u['type']).air and profile(u['type']).roles & {'armor','siege','inf'}]
    def in_reach(p):
        return (aim and dist(aim,p)<=20 and sum(dist(c,p)<=32 for c in column)>=4)
    ranked=[]
    # A hardpoint covering another defence is a useful second choice if
    # every exposed factory is being occupied by our own troops.
    guns=[e for e in roofs if e['type'] in GUNS]
    clustered=[e for e in guns if any(v['id']!=e['id'] and dist(v['cell'],e['cell'])<=6 for v in guns)]
    for e in {t['id']:t for t in targets+clustered}.values():
        p,t=e['cell'],e['type']
        joined=bool(in_reach(p))
        prev=history.get((e['id'],t,tuple(p)))
        if prev:
            start,low=prev['start'],prev['low']
            # Never interpret an invisible target or the send receipt as
            # a kill. Prefer finishing a wounded survivor when possible.
            if e['hp']>=.8*(e.get('max') or start) and e['hp']>start-low and not joined:
                continue
        production=t in TYPES['factory'] or t in AIRFIELDS or t in TYPES['barracks']
        tier=(0 if prev and e['hp']<=prev['start']-prev['low'] else
              1 if t in GOALS else 2 if production else 3 if t in TYPES['yard'] else
              4 if t in INDUSTRY else 5 if t in GUNS else 6)
        ranked.append(((p!=preferred,not joined,tier,_rank(e,roofs,aim,preferred)),e))
    return [e for _,e in sorted(ranked,key=lambda r:r[0])]


def _target(s,key,rule,orders,preferred,avoid,impacts,history=None):
    objects=[u for u in s['objects'] if u.get('cell') and (u.get('hp') or u.get('constructing'))]
    foes=[e for e in objects if e['side']==2 and e.get('hp')]
    visible=[e for e in foes if e['id'] not in avoid and not e.get('shared') and not e.get('constructing')]
    friend=[u for u in objects if u['side'] in (0,1)]
    if key in SUPPORT:
        return support(s,key,rule,objects,friend,foes,orders,preferred,avoid,impacts,_danger(objects,orders))
    if not visible:
        return
    goal=s.get('_wave_target_cell') or ((s.get('_doctrine') or {}).get('area') or {}).get('center')
    if key==IRON:
        if point:=shield(s,rule,friend,foes,preferred):
            return point
        if goal:
            if point:=_iron(s,friend,foes,goal):
                return point
            # The column can meet the enemy well before its strategic destination.
            # Only follow real in-range combat and retain _iron's infantry,
            # minimum group, inhibitor and special mission protections.
            wave=set(s.get('_wave_members',()))
            contact={u.get('target') for u in friend if u['id'] in wave and u['kind']==1
                     and (u.get('CanFireAtTarget') or u.get('TargetInRange'))}
            for enemy in visible:
                if enemy['id'] in contact and dist(enemy['cell'],goal)>17:
                    if point:=_iron(s,friend,foes,enemy['cell']):
                        return point
        return
    if key in AURA:
        return _boost(key,rule,friend,foes,set(s.get('_wave_members',())))
    industry=[u for u in visible if u['kind']==3 and u['type'] in (INDUSTRY|AIRFIELDS)
              and not mo_rules().get(u['type'].lower(),{}).get('fakeof')]
    targets=sorted(industry,key=lambda e:_rank(e,industry,goal,preferred))
    protected=[u for u in foes if u['id'] in avoid]
    if key in (POST,CLONES):
        if key==CLONES:
            group=set(s.get('_wave_members',()))
            # Drop the three clones behind a real advancing force, not into
            # enemy AA batteries or on an unrelated factory's footprint.
            targets=[u for u in friend if u['side']==0 and u['id'] in group
                     and (u.get('TargetInRange') or u.get('CanFireAtTarget'))]
            if len(targets)<3:
                return
        if targets:
            return _land(s,objects,targets[:8],rule,foes,protected,impacts,key==CLONES)
        return
    # When the column is already inside the yard, still look for an exposed
    # rear installation. Prefer a visible safe blast anchored on a refinery,
    # reactor or radar covering another real building over firing on allies.
    roofs=[u for u in visible if u['kind']==3 and not mo_rules().get(u['type'].lower(),{}).get('fakeof')]
    rear=[u for u in roofs if u['type'] in RESERVE_TARGETS and
          any(t['id']!=u['id'] and dist(u['cell'],t['cell'])<=8 for t in roofs)]
    targets.extend(sorted(rear,key=lambda e:_rank(e,roofs,goal,preferred)))
    if not targets and key in BLAST and key!='greattempestspecial':
        last=[e for e in roofs if eligible_structure(e['type'])]
        targets.extend(sorted(last,key=lambda e:_rank(e,last,goal,preferred)))
    if key==DOMINATOR and history:
        targets=_dominator_sites(s,targets,roofs,friend,history,preferred)
    # Great Tempest's MO warhead has zero structural verses. Strike actual
    # ground concentrations with it, not an empty construction yard.
    if key in ('greattempestspecial',MAGNET) or (not targets and key!='psychicdominatorspecial'):
        troops=[e for e in visible if e['kind'] in (0,1) and not profile(e['type']).air
                and (key!=MAGNET or e['kind']==1 and profile(e['type']).roles & {'armor','inf','siege'})]
        size,spread=(3,4) if key==MAGNET else (6,6)
        if len(troops)<size:
            return
        points={tuple(e['cell']) for e in troops}
        cells=sorted(points,key=lambda p:(dist(p,goal),p) if goal else p)[:48]
        dense=[(-sum(dist(p,e['cell'])<=spread for e in troops),p) for p in cells]
        targets=[dict(cell=list(p)) for n,p in sorted(dense) if n<=-size]
    if not targets:
        return
    radius=max(float(rule.get('range',9))+4,17 if key=='lightningstormspecial' else 0)
    paths=list(_danger(objects,orders))
    for e in targets:
        p=e['cell']
        if any(dist(c,p)<=r+radius for _,c,r in impacts) or _denied(rule,p,foes):
            continue
        if any(dist(p,t['cell'])<=radius for t in protected):
            continue
        if any(not _safe(a,b,[(p,radius)]) for a,b in paths):
            continue
        if key=='harbingerspecial' and any(dist(p,t['cell'])<=14 and
                (GUNS.get(t['type'],(0,0))[1] or 'aa' in profile(t['type']).roles) for t in foes):
            continue
        return list(p)


class SuperFire:
    """One controller per seat session. Receipt Ok alone doesn't prove a shot."""
    def __init__(self):
        self.since={}
        self.pending={}
        self.probes={}
        self.rejected={}
        self.check_after={}
        self.next_edge=0
        self.dom_choice=None
        self.dom_sent=None
        self.dom_history={}
        self.dom_session=None
        self.impacts=[]
        self.held=False
        self.seen=0
        self.requested={}
        self.status=''

    def observe(self,s,priority):
        now=s['frame']
        session=s.get('session'),s.get('house')
        if self.dom_session!=session:
            self.dom_history.clear()
            self.dom_sent=None
            self.dom_session=session
        self.dom_choice=None
        if priority.latest_player>self.seen:
            self.seen=priority.latest_player
            if PAUSE.search(priority.latest_text):
                self.held=True
            elif RESUME.search(priority.latest_text):
                self.held=False
        self.requested.clear()
        self.impacts=[v for v in self.impacts if v[0]>now]
        charged={w['type'].lower() for w in s.get('superweapons',()) if w.get('ready')}
        self.since={k:self.since.get(k,now) for k in charged & (MANAGED|RECON)}
        # A hidden inhibitor may prevent a launch while the charge stays
        # full. Free only that exact failed marker for another scout.
        self.rejected={k:t for k,t in self.rejected.items() if now<t}
        for key,(search,pos,issued) in list(self.probes.items()):
            if key not in charged:
                del self.probes[key]
            elif now-issued>=96:
                del self.probes[key]
                if search.sent.get(pos)==(issued,True):
                    del search.sent[pos]
                self.rejected[key,pos]=now+1440
        if self.rejected:
            s['_recon_rejected']=tuple(self.rejected)
        else:
            s.pop('_recon_rejected',None)
        for key,(frame,cell) in list(self.pending.items()):
            if key not in charged:
                if key==DOMINATOR and self.dom_sent:
                    if any(w['type'].lower()==key and w.get('ready')==0 for w in s.get('superweapons',())):
                        ident,start=self.dom_sent
                        self.dom_history[ident]=dict(frame=frame,start=start,low=start)
                    self.dom_sent=None
                del self.pending[key]
                self.check_after.pop(key,None)
            elif now-frame>=96:
                del self.pending[key]
                if key==DOMINATOR:
                    self.dom_sent=None
                if key in SUPPORT:
                    self.check_after[key]=now+320
                self.impacts=[i for i in self.impacts if i[1]!=cell]
        if self.dom_history:
            while len(self.dom_history)>48:
                del self.dom_history[next(iter(self.dom_history))]
            for e in s['objects']:
                if (e.get('kind')!=3 or e.get('side')!=2 or e.get('shared')
                        or not e.get('hp') or not e.get('cell')):
                    continue
                shot=self.dom_history.get((e['id'],e['type'],tuple(e['cell'])))
                if shot and 210<=now-shot['frame']<=1200:
                    shot['low']=min(shot['low'],e['hp'])

    def prefer(self,orders,scouts):
        """Move managed model requests to the final fresh-state check. Preserve
        all movement/scout indexes before squad and mailbox bookkeeping."""
        out,indices=[],[]
        for i,a in enumerate(orders):
            key=str(a.get('product','')).lower()
            if a['op']=='superweapon' and key in MANAGED:
                self.requested[key]=a.get('cell')
                continue
            if i in scouts:
                indices.append(len(out))
            out.append(a)
        return out,indices

    def advance(self,s,priority,field,orders):
        self.status=''
        if not ready(s) or not self.since or len(orders)>=32:
            return
        if self.held or field and field.hold:
            self.status='遵令保留超武'
            return
        # Never take a reserved engineer objective or a special team's target.
        avoid=set(field.special.targets|field.support.targets) if field else set()
        if priority.operation and priority.operation.target:
            avoid.add(priority.operation.target['id'])
        avoid.update(a['target'] for a in orders if a['op'] in ('enter','capture','plant_c4') and 'target' in a)
        attack=priority.attack
        if attack and not attack.done and not attack.cancel:
            s=dict(s,_wave_members=attack.members,_wave_target_cell=(attack.objective or {}).get('cell'))
        elif field and field.wave.target and not field.wave.reason:
            s=dict(s,_wave_members=field.wave.members,_wave_target_cell=field.wave.target['cell'])
        issued={a['product'].lower() for a in orders if a['op']=='superweapon'}
        rules=mo_rules()
        choices={sw['type'].lower():sw['type'] for sw in s.get('superweapons',()) if sw.get('ready')}
        for key in sorted(self.since.keys() & choices.keys(),key=lambda k:
                          (k not in self.requested,k not in BLAST,k!=IRON,k in SUPPORT,self.since[k],k)):
            if key in self.pending or key in issued or manual_power_issue(key):
                continue
            if key==IRON and field and (field.special.kind=='铁幕车' and field.special.reserved or
                    s.get('_doctrine',{}).get('special')=='铁幕车' and '铁幕车' in field.special.offer):
                continue
            rule=rules.get(key)
            if not rule:
                continue
            cost=max(0,-int(rule.get('money.amount',0)))
            if cost and (SuperBuild._funds(s)-s.get('_player_reserve',0)<cost or priority.locked):
                continue
            if key in SUPPORT:
                if (issued or priority.active or s['frame']<self.check_after.get(key,0)
                        and key not in self.requested):
                    continue
                if key not in self.requested and SuperBuild._funds(s)-s.get('_player_reserve',0)<cost+3000:
                    continue
                self.check_after[key]=s['frame']+64
            if (rule.get('ispowered') in ('yes','true') and s.get('power') and
                    s['power'][0]<s['power'][1]):
                continue
            if key in RECON:
                # An explicit player or model mission always keeps its own
                # target. Never treat attack-plane powers as reconnaissance.
                if (not field or priority.active or self.requested or issued or
                        not field.search.points):
                    continue
                pos=field.search.priority(air=True)
                if pos and recon_available(s,key,pos):
                    field.search.send(pos,air=True)
                    self.probes[key]=(field.search,tuple(pos),field.search.now)
                    self.status=f'侦察待核实位置 {pos}'
                    return dict(op='superweapon',units=[],product=choices[key],cell=list(pos))
                continue
            pos=_target(s,key,rule,orders,self.requested.get(key),avoid,self.impacts,self.dom_history)
            if not pos and key=='nukespecial' and s['frame']>=self.next_edge:
                self.next_edge=s['frame']+96
                live=[u for u in s['objects'] if u.get('cell') and (u.get('hp') or u.get('constructing'))]
                pos=nuclear_edge(s,rule,avoid,self.impacts,_danger(live,orders))
            if pos:
                name=choices[key]
                if key==DOMINATOR:
                    self.dom_choice=next((((e['id'],e['type'],tuple(pos)),e['hp'])
                        for e in s['objects'] if e.get('kind')==3 and e.get('side')==2
                        and e.get('hp') and not e.get('shared') and e.get('cell')==pos),None)
                self.status=f'{name} → {pos}，就绪后 {s["frame"]-self.since[key]} 帧'
                return dict(op='superweapon',units=[],product=name,cell=list(pos))
        self.status='超武等待有效目标、供电或安全窗口'

    def sent(self,frame,order):
        key=order['product'].lower()
        self.pending[key]=(frame,order['cell'])
        if key==DOMINATOR and self.dom_choice and self.dom_choice[0][2]==tuple(order['cell']):
            self.dom_sent=self.dom_choice
        if key in BLAST or key==WALL:
            self.impacts.append((frame+480,order['cell'],float(mo_rules()[key].get('range',9))+4))
