"""Campaign context and accepted factory lots for the next autonomous column."""
from collections import Counter, deque
from contextlib import closing
import json
import sqlite3

from unit_roles import profile
from force_plan import CONTROL, LINES, building_hit
from siege_supply import standoff
from upgrade_slots import mo_rules


def previous_orders(wd,country):
    """Consult only the last visible completed skirmish by this actual country."""
    ident=next((i for i,c in mo_rules().get('countries',{}).items() if c==country),None)
    if not ident:return Counter(),''
    path=wd.parent.parent/'memory'/'teammate.sqlite3'
    try:
        if not path.is_file():return Counter(),''
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.08)) as db:
            for f, in db.execute("""SELECT facts FROM games WHERE country=? AND run LIKE 'team-%'
                  AND run<? AND run NOT IN (SELECT run FROM hidden) ORDER BY run DESC LIMIT 5""",
                  (ident,wd.name)):
                data=json.loads(f)
                orders=data.get('排产受理') or {}
                counts=Counter({k:n for k,n in orders.items() if isinstance(k,str) and type(n)==int and n>0})
                if sum(counts.values())>=20:return counts,data.get('主力打法','')
    except (OSError,sqlite3.Error,ValueError,TypeError,AttributeError):
        pass
    return Counter(),''


# Competing packages, intersected with the actual seat menu. Choose between
# them on observed opposition and prior use; never manufacture an unlock.
PACKAGES={
    'unitedstates':('ABRM BASS GGI','ETNK ENFO RIOT AERO','COMA ABRM ENFO'),
    'europeans':('CHRTNK SREF GGI','MGTK MTNK SNIPE','THOR AMC ENFO'),
    'pacific':('BFRT BLZZ VCARR','KTNK HOWI GGI GHOST','BFRT CLEG ENFO'),
    'ussr':('TTNK V3 FLAMER','HTNK SHOCK DESO DRON','ZEP WOLF TTNK FLAKT'),
    'latin':('APOC BURA SHK','JTNK MOTOR FLAMER','SCHP ZEP JTNK DESO'),
    'chinese':('EMPR CTNK DESOR','CTNK SENT FLAMER','EMPR FLAKT DESOR'),
    'psicorps':('MARA TELE VIRUS','LTNK MIND YURIPR HARP','BASIL DISK YAHCR DUNE'),
    'scorpioncell':('SCAV PLAG YTNK','QTNK SCRG TRIKE BRUTE','BASIL YURI HARP SCAV'),
    'headquaters':('DEVO STALKER HARP','STNK SHADOW VIRUS','BASIL DISK SHADOW YURI'),
    'guild1':('CYCL MEGA TERA','SHRAY CYCL KNIGHT'),
    'guild2':('DRACO TARCHIA TERA','ZORB DRACO KNIGHT'),
    'guild3':('ROACH PROME BANE','GHTNK ROACH TERA'),
}


STYLES={
    'unitedstates':('重装远炮','步坦协同','空地突击'),
    'europeans':('重甲光棱','装甲狙击','空地掩护'),
    'pacific':('要塞攻坚','机动突击','重装步兵协同'),
    'ussr':('磁能远炮','装甲反步','飞艇突击'),
    'latin':('重炮推进','快速侧击','空地突击'),
    'chinese':('重装反步','防空步坦','重甲突破'),
    'psicorps':('磁控攻坚','控制支援','空中压制'),
    'scorpioncell':('重炮推进','机动反甲','空地协同'),
    'headquaters':('重装攻坚','机动反步','空地牵制'),
    'guild1':('重甲护卫','步坦突击'),
    'guild2':('远炮推进','步坦协同'),
    'guild3':('重甲突击','机动防空'),
}


def pressures(plan):
    # The local front wins unless it is our base that needs immediate help.
    contact=plan.local if plan.focused and plan.local and not plan.emergency else plan.threat
    p=Counter({r:contact[r] for r in ('inf','armor','aa','fort','flak')})
    if not plan.emergency and (not plan.focused or not sum(p.values())):
        p.update({k:plan.local[k] for k in ('fort','flak')})
        p['fort']=max(p['fort'],plan.base_guns)
    return p


def demand(t,p):
    traits=profile(t).roles
    value=0
    if 'aa' in traits:value+=p['aa']*1.6
    if 'inf' in traits:value+=p['inf']
    if 'armor' in traits or t in CONTROL:value+=p['armor']
    if standoff(t) or building_hit(t)>=30:value+=p['fort']*2
    return value/(10+sum(p[k] for k in ('inf','armor','aa','fort')))


class Mix:
    """One seat, not a global random seed. Only accepted orders count as use."""
    def __init__(self):
        self.recent={k:deque(maxlen=10) for k in LINES}
        self.issued=Counter()
        self.last_wave=Counter()
        self.label=''
        self.last_style=''
        self.package=()
        self.candidates=set()
        self.recheck=0
        self.country=''

    def launched(self,types):
        self.last_wave=Counter(types)
        self.last_style=self.label
        self.label=''
        self.package=()
        self.recheck=0

    def accept(self,plan,orders,ack):
        seen=set()
        for a,status in zip(orders,ack.get('statuses') or []):
            t=a.get('product')
            if status!='Ok' or a['op']!='queue' or t not in self.candidates:continue
            self.issued[t]+=1
            if t not in seen:
                self.recent[plan.options[t]].append(t)
                seen.add(t)

    def observe(self,plan,s):
        available=plan.candidates|plan.wings
        country=str(s.get('country_name') or '').lower()
        if available==self.candidates and self.country==country and plan.frame<self.recheck:return
        self.country=country
        self.candidates=available
        self.recheck=plan.frame+240
        p=pressures(plan)
        variants=[]
        total=max(1,sum(plan.previous[t] for t in available))
        for label,group in zip(STYLES.get(country,()),PACKAGES.get(country,())):
            team=tuple(t for t in group.split() if t in available)
            if len(team)<2:continue
            if not any(profile(t).tier>=2 for t in team):continue
            if any(t in plan.wings for t in team) and p['flak']>=5:continue
            overlap=sum(plan.previous[t] for t in team)/total
            repeat=sum(self.last_wave[t] for t in team)/max(1,sum(self.last_wave.values()))
            maturity=sum(profile(t).tier>=2 for t in team)/len(team)
            response=sum(demand(t,p) for t in team)/len(team)
            prior=self.last_style or plan.last_style
            # Vary a viable plan when the last one dominates. A clear front
            # counter, the only viable tech branch or a human request can repeat.
            weight=(.24*len(team)+response*2.8+.6*maturity-2.3*overlap-3*repeat
                    +.18*(team==self.package)-1.3*(prior==label))
            variants.append((weight,team,label))
        _,self.package,self.label=max(variants,default=(0,(),''))

    def bias(self,plan,line,pool,pressure):
        """Compare types sharing a real factory, not tank counts to barracks speed."""
        recent=self.recent[line]
        prior=max(1,sum(plan.previous[t] for t in pool))
        prev_wave=max(1,sum(self.last_wave[t] for t in pool))
        factors={}
        for t in pool:
            match=demand(t,pressure)
            skew=plan.previous[t]/prior + self.last_wave[t]/prev_wave
            # A needed counter may repeat. A generic preference loses its power
            # once accepted repeatedly. No RNG and no match-wide build caps.
            repeat=recent.count(t)+int(bool(recent) and t==recent[-1])
            factor=(1+.42*match)*(2.35 if t in self.package else 1)
            factor/=1+(repeat*.45+skew*1.7)/(1+1.3*match)
            if profile(t).tier>=2 and not self.issued[t] and recent:
                factor*=1.7
            factors[t]=factor
        return factors

    def report(self,plan):
        if not self.candidates:return {}
        result={}
        if self.package:result.update(方向=self.label,本波搭配=list(self.package))
        if plan.last_style:result['同国上局打法']=plan.last_style
        for key,data in (('同国上局常用',plan.previous),('上波主力',self.last_wave)):
            pairs=Counter({t:data[t] for t in sorted(self.candidates) if data[t]}).most_common(3)
            if pairs:result[key]=dict(pairs)
        fresh=[t for t in self.candidates if not self.issued[t] and not plan.stock[t] and profile(t).tier>=2]
        if fresh:result['已解锁未上场']=sorted(fresh,key=lambda t:(t not in self.package,-profile(t).tier,t))[:6]
        if plan.wings:result['车厂空中编队']=sorted(plan.wings)
        return result
