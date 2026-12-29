"""Adaptive army replenishment for the allied skirmish seat.

The model chooses preferences, the live sidebar and a whole-army deficit decide
the next five. Never enqueue a speculative tail or edit a player's order.
"""
from collections import Counter
from functools import lru_cache
from math import dist

from air_sortie import INDUSTRY, SPECIAL_BUILDINGS, SUPPORT, strike_candidate
from bot_rules import AIRFIELDS, PAD_AIRCRAFT, air_capacity, lane, factory_snapshot, LANE_NAMES
from defense_layout import GUNS
from economy import MINERS, REFINERIES
from mission_intel import MCVS
from assault_roster import assembly_points,carrying_cargo,is_naval
from player_tools import ready
from production import BATCH, SCOUTS, TECH, single, title
from siege_supply import fire_group,siege_range,standoff
from unit_roles import _percent, profile
from upgrade_slots import mo_rules

LINES=('Vehicle','Infantry')
SPECIALISTS={'AHMV','BOREK','ARMA'}
CONTROL={'YURI','YURIPR','MIND'}
CORE={'inf','armor','siege'}
FORM_UP=24
ROLE={'inf':'反步','armor':'反甲','siege':'攻城','aa':'防空','support':'支援'}
CONTACT_LIFE=1200


@lru_cache(maxsize=512)
def building_hit(t):
    """Nominal direct burst vs production armor. Never treat a debuff as a bomb."""
    rules=mo_rules()
    row=rules.get(t.lower(),{})
    best=0
    for key,name in row.items():
        if key not in ('primary','secondary') and not (key.startswith('weapon') and key[6:].isdigit()):
            continue
        w=rules.get(name,{})
        projectile=rules.get(w.get('projectile'),{})
        if projectile.get('ag')=='no':
            continue
        try:
            burst=int(w.get('burst',1))
            # FOX uses a one-damage carrier. LIONH has a real primary bomb
            # plus a one-damage EMP payload; keep its bomb in that case.
            if float(w.get('damage',0))<=1:
                w=rules.get(projectile.get('airburstweapon'),{})
            damage=float(w.get('damage',0))
        except (ValueError,TypeError):
            continue
        if damage<=1 or rules.get(w.get('projectile'),{}).get('ag')=='no':
            continue
        wh=rules.get(w.get('warhead'),{})
        bands=wh.get('verses','').split(',')[6:9]
        if len(bands)==3:
            armor=('wood_b','steel_b','concrete_b')
            rate=sum(_percent(wh.get('versus.'+a,b).strip()) for a,b in zip(armor,bands))/300
            best=max(best,damage*burst*rate)
    return best


def regular(t):
    p=profile(t)
    return not single(t) and (t in CONTROL or bool(p.roles & {'inf','armor','siege','aa'}))


def unique_gun(t):
    # A real, ground-capable battery with a one-unit cap, not a hero or APC.
    return (bool(t) and single(t) and standoff(t)
            and mo_rules().get(t.lower(),{}).get('buildlimit')=='1')


def ground_roles(t):
    """Actual ground shooters, not aircraft, controller beams or empty APCs."""
    p=profile(t)
    if (t in SPECIALISTS or t in ('HTK','SCAR') or p.air or is_naval(t)
            or p.roles & {'special','support'}):
        return frozenset()
    roles=p.roles & CORE
    if 'siege' in roles and not siege_range(t):
        return roles-{'siege'}
    return roles


@lru_cache(maxsize=512)
def hull(t):
    """A durable direct-fire vehicle, not just an anti-armour weapon.

    Keep the rule independent of country. Aircraft, infantry, attack drones,
    specialist transports and long-range batteries cannot screen a column.
    """
    if 'armor' not in ground_roles(t) or fire_group(t):
        return 0
    rules=mo_rules()
    row=rules.get(t.lower(),{})
    if row.get('category')!='afv' or row.get('suicide')=='yes':
        return 0
    try:
        hp=int(row.get('strength',0))
        weapon=rules.get(row.get('primary'),{})
        return hp if hp>=230 and float(weapon.get('range',0))<10 else 0
    except (ValueError,TypeError):
        return 0


def add_squad(army,t,n):
    if group:=fire_group(t):
        army[group]+=n
    roles=ground_roles(t)
    if roles:
        army['ground']+=n
        for role in roles:
            army[role]+=n
    if 'aa' in profile(t).roles and not profile(t).air:
        army['aa']+=n
    if hull(t):
        army['hulls']+=n


class ForcePlan:
    def __init__(self):
        self.contacts={}
        self.prefer={}
        self.last={}
        self.key=None
        self.frame=-1
        self.options={}
        self.latest={}
        self.paused={}
        self.idle=None
        self.review=None
        self.filled=set()
        self.sent={}
        self.limited={}
        self.pending_guns={}
        self.flights=set()
        self.screen_lots=0
        self.screen_goal=0

    def observe(self,s):
        key=(s.get('session'),s.get('house'))
        if self.key!=key or s['frame']<self.frame:
            self.__init__()
            self.key=key
        self.frame=s['frame']
        self.doctrine=s.get('_doctrine') or {}
        if self.review!=self.doctrine.get('version'):
            self.review=self.doctrine.get('version')
            self.filled.clear()
        self.prefer={t:end for t,end in self.prefer.items() if end>=self.frame}
        self.own=Counter()
        self.homes=assembly_points(s)
        self.unit={}
        for u in s['objects']:
            i,t=u['id'],u['type']
            if u['side']!=2 or (u.get('hp') or 0)<=0:
                self.contacts.pop(i,None)
            if (u.get('hp') or 0)<=0:
                continue
            if u['side']==0:
                self.own[t]+=1
                self.unit[i]=u
            elif u['side']==2 and u['kind']!=3:
                p=profile(t)
                if p.roles & {'miner','scout'} or p.roles=={'special'}:
                    self.contacts.pop(i,None)
                    continue
                tag='aa' if p.air or u['kind']==2 else 'inf' if u['kind']==0 else 'armor'
                self.contacts[i]=(self.frame,tag,'aa' in p.roles)
        for e in s.get('events',()):
            if e.get('kind')=='killed':
                self.contacts.pop(e.get('unit'),None)
        self.contacts={i:r for i,r in self.contacts.items() if self.frame-r[0]<CONTACT_LIFE}
        self.foes=Counter(tag for _,tag,_ in self.contacts.values())
        self.threat=Counter()
        for seen,tag,aa in self.contacts.values():
            weight=1-(self.frame-seen)/CONTACT_LIFE
            self.threat[tag]+=weight
            if aa:
                self.threat['flak']+=weight

        # Replace the force at home while the last wave is still fighting.
        # Count each queued unit once, but never report a queue as fielded.
        self.reserve=Counter()
        self.at_home=Counter()
        for u in self.unit.values():
            if (u['kind'] in (0,1) and not u.get('shared') and not u.get('constructing')
                    and not u.get('deployed') and not u.get('bunker_id') and not carrying_cargo(u) and u.get('cell')
                    and not ('mission' in u and u['mission'] is None and u.get('moving') is None)
                    and u['hp']*2>=(u.get('max') or 1)
                    and (not self.homes or any(dist(u['cell'],h)<=36 for h in self.homes))):
                add_squad(self.reserve,u['type'],1)
                self.at_home[u['type']]+=1
        self.army=self.reserve.copy()
        self.stock=self.own.copy()
        for f in factory_snapshot(s).values():
            if t:=f.get('type'):
                rows=f.get('排队明细',())
                head=1 if rows else max(1,f.get('queued',1))
                self.stock[t]+=head
                add_squad(self.army,t,head)
                for name,n in rows:
                    self.stock[name]+=n
                    add_squad(self.army,name,n)
        self.lanes={a['type']:lane(a) for a in s['buildable']}
        for k,f in s['factories'].items():
            if f.get('type'):
                self.lanes.setdefault(f['type'],k)
        self.paused={k:t for k,t in self.paused.items() if s['factories'].get(k,{}).get('type')==t}
        self.prices={a['type']:a['cost'] for a in s['buildable']
                     if type(a.get('cost'))==int and a['cost']>0}
        self.flights={a['type'] for a in s['buildable'] if a.get('kind')==2 and lane(a)=='Aircraft'
                      and a['type'] in self.prices and a['type'] in PAD_AIRCRAFT
                      and a['type'] not in SUPPORT and building_hit(a['type'])>0}
        self.options={t:line for t,line in self.lanes.items()
                      if line in LINES and t in self.prices and t not in SPECIALISTS and regular(t)}
        # Do not put a capped product into the five-unit weighting, including
        # after its first order. A second siege slot may need a normal cannon.
        self.limited={a['type']:lane(a) for a in s['buildable'] if a.get('kind') in (0,1)
                      and lane(a) in LINES and a['type'] in self.prices and unique_gun(a['type'])}
        self.pending_guns={t:end for t,end in self.pending_guns.items() if not self.stock[t] and end>self.frame}
        self.active=bool(self.limited) or any(profile(t).tier>=2 for t in self.options) or (
            bool(self.options) and ('Vehicle' in self.options.values()
                                    or bool(self.homes) and any(self.own[t] for t in REFINERIES)))
        self.miners=sum(self.stock[t] for t in MINERS)
        self.emergency=any(u['side']==2 and u['kind']!=3 and u.get('hp',0)>0
                           and u.get('cell') and u['id'] in self.contacts
                           and any(dist(u['cell'],c)<=16 for c in self.homes)
                           for u in s['objects'])
        # Distinguish stranded surplus from troops fighting on a distant front.
        self.hold=''
        if not self.emergency and self.reserve['ground']>=FORM_UP:
            if self.doctrine.get('regroup'):
                self.hold='按战略先用现役'
            elif ((s.get('traffic') or {}).get('拥堵点数') and
                  self.reserve['ground']>=max(2*FORM_UP, sum(self.foes.values()))):
                self.hold='出口拥堵，先消化基地积兵'
        self.local=Counter()
        goal=(self.doctrine.get('area') or {}).get('center') or next((u['cell'] for u in s['objects'] if u['side']==2 and
                   u['id']==self.doctrine.get('target') and u.get('hp',0)>0),None)
        # A player need not name a specific tower. Absent a chosen sector,
        # use visible emplacements only, without duplicating mobile contacts.
        self.gun_range=0
        self.focused=bool(goal)
        # A mobile objective can be many screens away from the factories.
        # Account for each visible emplacement once, without diverting the wave
        # or folding all remote mobile patrols into the selected sector.
        bases=[u['cell'] for u in s['objects'] if u['side']==2 and u['kind']==3
               and u['type'] in INDUSTRY and u.get('cell') and u.get('hp',0)>0
               and not u.get('constructing')]
        self.base_guns=0
        self.base_range=0
        for u in s['objects']:
            if u['side']!=2 or (u.get('hp') or 0)<=0 or u.get('constructing'):
                continue
            if (u['type'] in GUNS and GUNS[u['type']][0] and u.get('cell')
                    and any(dist(u['cell'],c)<=18 for c in bases)):
                self.base_guns+=1
                self.base_range=max(self.base_range,GUNS[u['type']][0])
            if goal and (not u.get('cell') or dist(goal,u['cell'])>18):
                continue
            if goal and u['id'] in self.contacts:
                _,tag,aa=self.contacts[u['id']]
                self.local[tag]+=1
                self.local['flak']+=int(aa)
            elif u['type'] in GUNS:
                ground,aa=GUNS[u['type']][:2]
                self.local['fort']+=bool(ground)
                self.local['flak']+=bool(aa)
                self.gun_range=max(self.gun_range,ground)
        self.assault=bool(bases or self.local['fort']) and not self.emergency
        self.dual_infantry={t for t,line in self.options.items() if self.assault and line=='Infantry'
                            and 'inf' in ground_roles(t) and building_hit(t)>=15}
        self.artillery=any(standoff(t) for t in self.options)
        # Threats decay when the mobile front moves away. Reserve counts only
        # nearby usable units, not a distant army or the weapons of the infantry.
        tanks=max(self.threat['armor'],self.local['armor'])
        infantry=max(self.threat['inf'],self.local['inf'])
        self.screen_goal=(min(3*BATCH,max(BATCH,round(tanks/2),
                         min(round(self.reserve['ground']/5),round((tanks+infantry)/3))))
                         if tanks>=3 or infantry>=10 or self.emergency and tanks>=1 else 0)
        if not self.screen_goal or self.reserve['hulls']>=self.screen_goal:
            self.screen_lots=0
        if not self.active or any(s['factories'].get(k) for k in LINES):
            self.idle=None
        elif self.idle is None:
            self.idle=self.frame
        docks=sum(self.own[t] for t in REFINERIES)
        self.miner_goal=min(6,2*docks) if s['money']<15000 else min(2,docks)
        self.latest={k:v for k,v in self.latest.items() if self.frame-v[0]<600}

    def _rates(self):
        # A prior for unseen opponents remains even with a one-sided sample.
        threat=self.threat.copy()
        # The selected objective is a separate front. Global sightings still
        # matter but distant patrols should not dictate this entire column.
        if sum(self.local.values()) and not self.emergency:
            threat.update({k:v*max(1,sum(self.foes.values())/sum(self.local.values()))
                           for k,v in self.local.items()})
        n=8+sum(threat[k] for k in ('inf','armor','aa','fort'))
        wants={'inf':24+78*threat['inf']/n,'armor':31+100*threat['armor']/n,
               'aa':12+123*threat['aa']/n,'siege':28+100*threat['fort']/n,
               'support':14+40*threat['armor']/n}
        result=Counter()
        for role,amount in wants.items():
            candidates={}
            for t in self.options:
                p=profile(t)
                if role not in p.roles or (role=='support' and 'aa' in p.roles):
                    continue
                if t in ('SCAR','HTK','TELE') and role not in ('aa','support'):
                    continue
                # Keep baseline coverage if the sole counter is low-tech.
                quality=(0,1,4,14)[p.tier]
                if (role=='inf' and self.dual_infantry and self.options[t]=='Infantry'
                        and 'inf' in ground_roles(t)):
                    # Keep anti-infantry specialists, but a high tier alone
                    # should not crowd out troops that can also hurt a factory.
                    quality*=2 if t in self.dual_infantry else .25
                if role=='siege' and self.artillery and not standoff(t):
                    # Keep short-range grenadiers in the infantry pool, but
                    # don't buy them again to counter guns they cannot reach.
                    continue
                if p.air:
                    quality*=(.42+threat['fort']/n)/(1+5*threat['flak']/n)
                candidates[t]=quality
            total=sum(candidates.values())
            for t,q in candidates.items():
                result[t]+=amount*q/total
        return result

    def _battery(self,choices,army,rates):
        """Repair a missing capability before adding another duplicate lot."""
        if (self.emergency or self.doctrine.get('regroup') or army['ground']<FORM_UP
                or min(army['armor'],army['inf'])<3):
            return None
        forts=self.local['fort']
        # Supply genuine ground batteries for a future breach too. Distant
        # defences must not call in airships against a different local target.
        if self.artillery:
            forts=max(forts,self.base_guns)
        if self.hold and not forts:
            return None
        # A growing column needs additional guns against a *defended* front.
        # Long-range ground fire has its own count alongside generic siege.
        needed=min(army['ground']//5,2+min(12,forts))
        if self.artillery:
            # Larger formations can screen a second battery. Don't turn
            # an air wing or a support weapon into extra artillery slots.
            needed=max(needed,min(10,army['ground']//10))
            guns=[t for t in choices if standoff(t)]
            if guns and army['artillery']<needed:
                return max(guns,key=lambda t:(siege_range(t)>max(self.gun_range,self.base_range),
                                               rates[t],siege_range(t),-self.prices[t]))
        elif forts and not army['artillery']:
            # Some branches only offer a building attack on an escort's
            # secondary weapon or a flying gunship. Neither fills ground slots.
            safe_air=self.local['flak']<3
            options=[t for t in choices if fire_group(t)=='siege_support' or
                     fire_group(t)=='air_siege' and safe_air]
            usable=army['siege_support']+(army['air_siege'] if safe_air else 0)
            if options and usable<min(8,needed):
                return max(options,key=lambda t:(siege_range(t)>self.gun_range,
                                                 siege_range(t),rates[t]))
        return None

    def _unique_due(self,s,free,cash):
        """One limited gun may accompany a real screen. Queue receipts aren't escorts."""
        if (not self.limited or s.get('_player_active') or self.emergency or self.hold
                or self.doctrine.get('regroup') or self.reserve['ground']<FORM_UP
                or min(self.reserve['inf'],self.reserve['armor'])<3
                or self.threat['aa']>=3 and self.reserve['aa']*3<self.threat['aa']):
            return None
        choices=[t for t,line in self.limited.items() if line in free and self.prices[t]<=cash
                 and not self.stock[t] and t not in self.pending_guns]
        return max(choices,key=lambda t:(t in self.doctrine.get('prefer',()),siege_range(t)),default=None)

    def _screen(self,s,cash):
        """Rebuild the screen in time, without booking a future factory tail."""
        # Let the objective-specific counter picker respond to a massed
        # armour/air formation on the selected front. Global tank sightings
        # must not displace anti-air or tank control for this target.
        if not self.emergency and any(self.local[k]>=2*BATCH and
                self.local[k]>self.army[k] and (k=='aa' or self.army['hulls']>=BATCH)
                for k in ('aa','armor')):
            return None
        if (not self.screen_goal or self.army['hulls']>=self.screen_goal or self.hold
                or self.doctrine.get('regroup') or s.get('_player_active') or s.get('_player_reserve')
                or s.get('_restore_mcv') or s.get('_restoring') or self.screen_lots>=2
                or self.threat['aa']>=3 and self.army['aa']*3<self.threat['aa']):
            return None
        times={}
        for t,line in self.options.items():
            if line!='Vehicle' or not hull(t) or self.prices[t]*BATCH>cash:
                continue
            row=mo_rules().get(t.lower(),{})
            # Compare a lot on the same line. Power/factory bonuses are shared.
            # The actual bill always uses the live price, even for discounted tanks.
            try:
                clock=float(row.get('buildtime.cost',self.prices[t]))*float(row.get('buildtimemultiplier',1))
            except (TypeError,ValueError):
                continue
            if clock>0:
                times[t]=clock
        if not times:
            return None
        # First replace numbers fast. With a surviving screen, accept a
        # heavier follow-up if the extra armour justifies its longer build.
        ceiling=min(times.values())*(1.25 if self.army['hulls']<BATCH-1 else 2.1)
        return max((t for t in times if times[t]<=ceiling),
                   key=lambda t:(hull(t)/times[t],profile(t).tier,-self.stock[t],t))

    def _choose(self,line,rates,budget,army):
        pool=[t for t in self.options if self.options[t]==line and rates[t]>0]
        choices=[t for t in pool if self.prices[t]*BATCH<=budget]
        budget_limited=len(choices)<len(pool)
        trials=set()
        # A small force cannot spare an entire serial lot for controllers,
        # beam tanks or air support. Give priority to the missing jobs in
        # the next wave, including a real siege unit on its own branch.
        front=[t for t in choices if ground_roles(t)]
        cover=[t for t in choices if 'aa' in profile(t).roles and not profile(t).air]
        urgent=False
        if cover and self.threat['aa']>=3 and army['aa']*3<self.threat['aa']:
            choices=cover
            urgent=True
        elif gun:=self._battery(choices,army,rates):
            return gun
        elif front:
            if army['ground']<FORM_UP:
                choices=front
                # Reserve the shares of deferred aircraft / specialists for
                # ground troops, or the best tank looks overstocked at five.
                pool=[t for t in pool if ground_roles(t)]
            for role,minimum in (('siege',2),('armor',3),('inf',3),('aa',2)):
                if role=='aa' and army['ground']<20:
                    continue
                missing=[t for t in front if role in profile(t).roles]
                if role=='siege':
                    missing=[t for t in missing if siege_range(t)]
                    missing=[t for t in missing if standoff(t)] or missing
                if army[role]<minimum and missing:
                    choices=missing
                    urgent=True
                    break
        if not urgent and not self.emergency and army['ground']>=FORM_UP:
            # Reinforcement requests can repeat across strategy versions.
            # Avoid repeatedly feeding a fortified front with the same short
            # grenadiers, or packing the apron with more than one air wing.
            def surplus(t):
                if fire_group(t)=='air_siege':
                    return army['air_siege']>=8 or self.local['flak']>=3
                if line=='Infantry' and not standoff(t):
                    roles=profile(t).roles
                    if not self.local['fort'] and 'siege' not in roles:
                        return False
                    if any(army[r]<self.local[r] for r in roles & {'inf','armor','aa'}):
                        return False
                    outranged=0<siege_range(t)<=self.gun_range
                    return self.at_home[t]*(6 if outranged else 3)>=army['ground']
                return False
            choices=[t for t in choices if not surplus(t)]
            # Vehicle artillery takes the automatic siege share. A requested
            # infantry gun (ENFO) may still try one lot if it outranges the
            # observed defences. Keep it out of the normal weighted pool.
            if line=='Infantry' and self.artillery:
                trials={t for t,k in self.options.items() if k==line and not rates[t]
                        and self.prices[t]*BATCH<=budget and ground_roles(t)=={'siege'}
                        and siege_range(t)>self.gun_range and not surplus(t)}
        # A review requests one real trial lot per named type, not a tiny
        # score bonus. Acknowledgement consumes it; rejection leaves it due.
        # Do not convert a request to use an existing mass into more of it.
        def suitable(t):
            return ((t in choices or t in trials)
                    and (urgent or self.stock[t]*2<=sum(self.stock[k] for k in self.options))
                    and not (profile(t).air and self.local['flak']>=max(3,self.local['fort'])))
        if not self.emergency:
            # A recurring "more infantry" suggestion used to override a
            # traffic hold on every strategy refresh, even at 100+ soldiers.
            if self.hold and not urgent and not self.doctrine.get('regroup'):
                return None
            for t in self.doctrine.get('prefer',()):
                if t not in self.filled and suitable(t):
                    return t
            if self.hold and not urgent:
                return None
            # A tactical suggestion can select the next batch when the next
            # wave is viable. Avoid funding serial support-only formations.
            if self.reserve['ground']>=FORM_UP:
                for t in reversed(self.prefer):
                    if suitable(t) and self.stock[t]*3<sum(self.stock[k] for k in pool)+BATCH:
                        return t
        if not choices:
            return None
        if not urgent and line=='Infantry' and self.dual_infantry.intersection(choices):
            # Preserve urgent counters and explicit trials above. When the
            # infantry screen already exists, avoid another serial specialist lot.
            total_infantry=sum(self.stock[t] for t in pool)
            choices=[t for t in choices if t in self.dual_infantry or ground_roles(t)!={'inf'}
                     or 'aa' in profile(t).roles or self.stock[t]<BATCH
                     or self.stock[t]*6<total_infantry]
        # In the absence of a directed trial, counter the unopposed part
        # of the actual formation at this objective. Two production lines
        # can react independently to the same change of front.
        if not urgent and army['ground']>=FORM_UP:
            pressure=self.local if self.focused and self.local and not self.emergency else self.threat
            gaps={k:pressure[k]-army[k] for k in ('aa','armor','inf')}
            for role in sorted(gaps,key=gaps.get,reverse=True):
                if gaps[role]<=0:
                    break
                answers=[t for t in choices if role in profile(t).roles and not profile(t).air
                         and (t!='TELE' or self.stock[t]*3<army['armor'])]
                if answers:
                    # A counter in short supply is worth buying even when
                    # another role would normally get a greater share.
                    return max(answers,key=lambda t:(profile(t).tier,-self.stock[t],rates[t],t))
        total=sum(rates[t] for t in pool)
        size=sum(self.stock[t] for t in pool)+BATCH*2
        def rank(t):
            share=rates[t]/total
            gap=size*share-self.stock[t]
            return (gap,share,profile(t).tier,t)
        t=max(choices,key=rank)
        # Let cash accumulate for a high tier lot instead of consuming every
        # deposit on another affordable but already overrepresented unit.
        if not self.emergency and rank(t)[0]<0 and budget_limited:
            return None
        return t

    def _cash(self,s,player,orders):
        # Commitments are the outstanding balances, not full head prices.
        cash=s['money']-s.get('_outpost_reserve',0)
        ledger=s.get('commitments')
        for r in ledger or ():
            quotes=[r.get('balance',0)]+[c for _,c in r.get('tail',())]
            if any(type(c)!=int or c<0 for c in quotes):
                return 0
            cash-=sum(quotes)
        if ledger is None:
            for f in s['factories'].values():
                if f.get('type') and not f.get('ready'):
                    cash-=self.prices.get(f['type'],profile(f['type']).cost)*max(1,f.get('queued',1))
        for a in orders:
            if a['op']=='queue':
                cash-=self.prices.get(a['product'],profile(a['product']).cost)
        # Orders in a just-compiled batch have been removed from staged but
        # have not yet advanced the live mailbox.
        waiting=player.staged if orders and getattr(player,'staged',None) else player.tail
        for rows in waiting.values():
            for t,count in rows:
                cash-=count*self.prices.get(t,profile(t).cost)
        reserve=max([1800]+[price+900 for t,price in self.prices.items()
                            if t in TECH and not self.own[t]])
        power=s.get('power')
        if power and power[0]<power[1]:
            reserve+=1000
        if self.emergency:
            reserve=0
        elif self.idle is not None and self.frame-self.idle>=480:
            reserve=min(reserve,1400 if not self.miners else 800)
        return cash-reserve

    def _air_supply(self,s,player,orders,slots,cash):
        """Only use spare money and vacant docks on an idle aircraft line."""
        power=s.get('power')
        q=s['factories'].get('Aircraft',{})
        if (not slots or not self.flights or cash<5000 or s.get('_player_active')
                or s.get('_model_ready') or self.doctrine.get('regroup')
                or self.frame<=getattr(player,'air_ack',-1)
                or self.frame-self.last.get('Aircraft',-500)<96
                or (getattr(player,'staged',None) or {}).get('Aircraft')
                or q.get('type') or q.get('queued') or q.get('paused') or q.get('ready')
                or power and power[0]<power[1]):
            return []
        sold={i for a in orders if a['op']=='sell' for i in a.get('units',())}
        avoid={a.get('target') for a in orders if a['op'] in ('capture','enter')}
        counts=Counter(u['type'] for i,u in self.unit.items() if not u.get('shared')
                       and not u.get('constructing') and i not in sold)
        free=air_capacity(counts,s['factories'])['空余']
        pads=AIRFIELDS.intersection(counts)
        if not free or not pads:
            return []
        # Only count targets the existing pilots can actually lock. A shared
        # contact, an invulnerable building or a support plane is not a bomber.
        choices=[]
        for t in sorted(self.flights):
            row=mo_rules().get(t.lower(),{})
            if (self.prices[t]>cash-5000 or not pads.intersection(row.get('dock','').upper().split(','))):
                continue
            targets=[u for u in s['objects'] if u['id'] not in avoid and strike_candidate(t,u)
                     and (u['kind']!=3 or u['type'] in SPECIAL_BUILDINGS
                          or mo_rules().get(u['type'].lower(),{}).get('superweapon'))]
            if not targets:
                continue
            bombing=any(u['kind']==3 for u in targets)
            preferred=t in self.doctrine.get('prefer',())
            choices.append((preferred,building_hit(t) if bombing else 0,
                            -self.stock[t],profile(t).tier,-self.prices[t],t,bombing))
        if not choices:
            return []
        t,bombing=max(choices)[-2:]
        n=min(2 if bombing else 1,free,slots,int((cash-5000)//self.prices[t]))
        self.last['Aircraft']=self.frame
        self.latest['Aircraft']=(self.frame,t)
        return [dict(op='queue',units=[],product=t) for _ in range(n)]

    def receipt(self,orders,ack):
        # Current VERA does not expose a pause bit in offline factory rows.
        # Count accepted lots, not individual items or rejected submissions.
        vehicle=next((a.get('product') for a,result in zip(orders,ack.get('statuses',()))
                      if result=='Ok' and a['op']=='queue' and self.lanes.get(a.get('product'))=='Vehicle'),None)
        if vehicle:
            self.screen_lots=self.screen_lots+1 if hull(vehicle) and self.screen_lots<2 else 0
        for a,status in zip(orders,ack.get('statuses',())):
            t=a.get('product')
            if a['op']=='queue' and unique_gun(t):
                # The placement in the production line may trail acceptance.
                # A cancelled or unconfirmed request cannot lock the seat forever.
                if status=='Ok':
                    self.pending_guns[t]=self.frame+480
                else:
                    self.pending_guns.setdefault(t,self.frame+96)
            elif a['op']=='cancel' and status=='Ok':
                self.pending_guns.pop(t,None)
            line=self.lanes.get(t)
            if t in PAD_AIRCRAFT and a['op'] in ('queue','pause','cancel'):
                self.last['Aircraft']=self.frame
            if status!='Ok' or line not in LINES:
                continue
            if a['op']=='pause':
                self.paused[line]=t
            elif a['op'] in ('cancel','queue'):
                self.paused.pop(line,None)
                if a['op']=='queue':
                    self.prefer.pop(t,None)
                    if self.sent.get(t)==self.review and self.review is not None:
                        self.filled.add(t)
        self.sent.clear()

    def adopt(self,player,blocked):
        # Opening orders can outlive a tech unlock. At a batch boundary,
        # transfer only unsent, autonomous combat lots to the new selector.
        if not self.active:
            return
        for line,rows in list(player.tail.items()):
            if line not in LINES or line in blocked:
                continue
            keep=[]
            for t,n in rows:
                if t in self.options:
                    self.prefer.setdefault(t,self.frame+240)
                else:
                    keep.append((t,n))
            if keep:
                player.tail[line]=keep
            else:
                player.tail.pop(line)
        player.staged=player.tail.copy()

    def steer(self,s,player,actions,formed=()):
        """Submitted only for model output. Direct player orders bypass this."""
        keep=[]
        limited={t for rows in player.tail.values() for t,n in rows if n>0 and unique_gun(t)}
        needed=self.miner_goal-self.miners-sum(n for rows in player.tail.values() for t,n in rows if t in MINERS)
        for a in actions:
            if not isinstance(a,dict):
                keep.append(a)
                continue
            op=a.get('op')
            t=a.get('product')
            if not s.get('_player_active') and isinstance(t,str):
                if op=='queue' and s.get('_restore_mcv') and self.lanes.get(t)=='Vehicle':
                    continue
                if s.get('_restoring') and t in MCVS and op in ('pause','cancel','queue'):
                    continue
            if op=='queue' and isinstance(t,str):
                if t in MINERS:
                    if needed<=0:
                        continue
                    a=dict(a,count=1)
                    needed-=1
                elif unique_gun(t) and type(a.get('count',1))==int and a.get('count',1)>0:
                    if self.lanes.get(t)=='Vehicle' and self._screen(s,self._cash(s,player,())):
                        continue
                    if (t in limited or t in self.pending_guns
                            or self.stock[t] and self.paused.get(self.lanes.get(t))!=t):
                        continue
                    limited.add(t)
                    a=dict(a,count=1)
                elif self.paused.get(self.lanes.get(t))==t:
                    a=dict(a,count=BATCH)
                elif (self.active and t in self.options and type(a.get('count',1))==int
                      and a.get('count',1)>0):
                    self.prefer[t]=self.frame+480
                    continue
                elif t in ('REPU','KAOS') and self.active and 'Infantry' in self.options.values():
                    # Disguise/self-destruct weapons have no formation job.
                    # Direct player missions are handled before model steering.
                    continue
                elif t in SCOUTS:
                    if self.stock[t]>=BATCH:
                        continue
                    a=dict(a,count=BATCH)
                elif (self.lanes.get(t) in LINES and type(a.get('count',1))==int
                      and a.get('count',1)>0):
                    # An autonomous request for a hero, transport or infiltrator
                    # must not book the sole lane for dozens of serial builds.
                    cap=1 if single(t) and not t.endswith('ENGINEER') else BATCH
                    a=dict(a,count=min(cap,a.get('count',1)))
            if formed:
                ids=a.get('units') or player.groups.get(str(a.get('group')))
                if isinstance(ids,list) and all(type(i)==int for i in ids):
                    left=[i for i in ids if i not in formed]
                    if ids and not left:
                        continue
                    if len(left)!=len(ids):
                        a=dict(a,units=left)
                        a.pop('group',None)
            keep.append(a)
        return keep

    def reinforce(self,s,player,blocked=(),orders=()):
        """Native queue orders; no backlog. The next snapshot decides again."""
        if (not (self.active or self.flights) or not ready(s) or s.get('_player_reserve',0)>0
                or len(orders)>=32):
            return []
        busy=set(blocked)|set(player.tail)|set(self.paused)
        # Let the existing lot drain. Refilling at queued==1 would otherwise
        # keep the last yard's replacement waiting forever.
        if s.get('_restore_mcv') and not s.get('_player_active'):
            busy.add('Vehicle')
        for a in orders:
            if a['op'] in ('queue','pause','cancel','take_product'):
                busy.add(self.lanes.get(a.get('product')))
                if a.get('product') in PAD_AIRCRAFT:
                    busy.add('Aircraft')
                busy.update(k for k,f in s['factories'].items() if f.get('type')==a.get('product'))
                if a['op']=='take_product':
                    busy.add({2:'Infantry',3:'Vehicle',5:'Aircraft'}.get(a.get('factory')))
        free=[]
        for line in LINES if self.active else ():
            q=s['factories'].get(line,{})
            if (line in busy or q.get('ready') or q.get('queued',1)>1 or q.get('paused')
                    or self.frame-self.last.get(line,-500)<24):
                continue
            free.append(line)
        air=self.flights and 'Aircraft' not in busy
        if not free and not air:
            return []
        cash=self._cash(s,player,orders)
        rates=self._rates()
        army=self.army.copy()
        out=[]
        # If there is only enough uncommitted cash or mailbox space for
        # one lot, do not let an older infantry lane starve the missing gun.
        screen=self._screen(s,cash) if 'Vehicle' in free else None
        due=None if screen else self._battery([t for t,k in self.options.items() if k in free
                                               and rates[t]>0 and self.prices[t]*BATCH<=cash],army,rates)
        limited=None if due or screen else self._unique_due(s,free,cash)
        first=self.limited.get(limited) or self.options.get(screen or due)
        for line in sorted(free,key=lambda k:(k!=first,self.last.get(k,-500))):
            one=limited and self.limited[limited]==line
            count=1 if one else BATCH
            if len(orders)+len(out)+count>32:
                break
            t=limited if one else screen if screen and line=='Vehicle' else self._choose(line,rates,cash,army)
            if not t:
                continue
            if one:
                self.pending_guns[t]=self.frame+96
            cash-=count*self.prices[t]
            add_squad(army,t,count)
            self.last[line]=self.frame
            if t in self.doctrine.get('prefer',()):
                self.sent[t]=self.review
            self.latest[line]=(self.frame,t)
            out.extend(dict(op='queue',units=[],product=t) for _ in range(count))
        if air:
            out.extend(self._air_supply(s,player,orders,32-len(orders)-len(out),cash))
        return out

    def report(self,wave):
        if not self.active and not wave and 'Aircraft' not in self.latest:
            return {}
        info={'近期敌兵车空':[self.foes[r] for r in ('inf','armor','aa')]}
        if self.active:
            info['基地附近地面主攻人数']=self.reserve['ground']
            if self.screen_goal:
                info['装甲前排_可用在产目标']=[self.reserve['hulls'],
                                       self.army['hulls']-self.reserve['hulls'],self.screen_goal]
            if self.artillery or self.limited or self.local['fort'] or self.base_guns or self.army['artillery']:
                info['攻坚火力']={'地面远炮':self.reserve['artillery'],
                               '远炮在产':self.army['artillery']-self.reserve['artillery'],
                               '对建筑支援':self.reserve['siege_support'],
                               '空中攻城':self.reserve['air_siege'],
                               '敌炮数及最远射程':[self.local['fort'],self.gun_range]}
                if self.limited:
                    info['攻坚火力']['单件远炮']=sorted(self.limited)
                if self.base_guns:
                    info['攻坚火力']['产线地防及最远射程']=[self.base_guns,self.base_range]
            if self.hold:
                info['暂缓常规补兵']=self.hold
            if self.filled:
                info['战略补兵已获回执']=sorted(self.filled)
            info['按缺口滚动补5']=sorted({LANE_NAMES[k] for k in self.options.values() if k not in self.paused})
            if self.paused:
                info['已暂停']=dict(self.paused)
        for line,(_,t) in self.latest.items():
            info[LANE_NAMES[line]+'最近下单']=[t,title(t),[ROLE[k] for k in ROLE if k in profile(t).roles]]
        info['主力']=wave or '凑齐混编、侦察目标，暂不分批送兵'
        return info
