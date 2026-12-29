"""Choose a column size before departure from visible threats and real replacement capacity."""
from math import ceil,dist
from defense_layout import GUNS
from raid_target import TYPES
from unit_roles import profile
from upgrade_slots import mo_rules


def strength(units):
    """Observed health and hulls, in equivalents of a 300 HP combatant.

    This is a mustering estimate, not simulated damage or predicted kills.
    An AA vehicle, airship or siege battery is not a replacement for a tank.
    """
    from force_plan import hull
    n=hp=full=vehicles=tanks=front=light=0
    weight=0.
    for u in units:
        t=u['type']
        p=profile(t)
        maximum=u.get('max')
        if not maximum:
            raw=mo_rules().get(t.lower(),{}).get('strength','')
            maximum=int(raw) if raw.isdigit() else u.get('hp')
        current=u.get('hp')
        if not current or current<=0 or not maximum or maximum<=0:
            continue
        current=min(current,maximum)
        hp+=current
        full+=maximum
        n+=1
        vehicle=u.get('kind')==1 and not p.air
        armor=vehicle and hull(t)>0
        vehicles+=vehicle
        tanks+=armor
        if armor:
            front+=current
        elif not p.air and u.get('kind') in (0,1) and current<300:
            light+=1
        # A damaged shooter still contributes fire. A durable direct-fire
        # vehicle additionally buys time for the second line to engage.
        value=(.35+.65*min(1.8,current/300))*(.55+.45*current/maximum)
        if armor:
            value*=1.20
        elif p.roles.isdisjoint(('inf','armor','siege')):
            value*=.65
        weight+=value
    return dict(人数=n,折算战力=round(weight,1),实血率=round(100*hp/max(1,full)),
                地面车辆=vehicles,前排装甲=tanks,前排有效血量=front,轻装占比=round(100*light/max(1,n)))


class Muster:
    def __init__(self):
        self.started=None
        self.best=0
        self.grew=0
        self.queue={}
        self.working=0
        self.goal=0
        self.count=0
        self.capacity=0
        self.local=0
        self.ready=False
        self.quality={}
        self.roster={}

    def assess(self,s,home,pool):
        frame=s['frame']
        self.goal=self.count=0
        if len(pool)<6:
            self.started=None
            self.best=0
        if len(pool)>=13 and self.started is None:
            self.started=self.grew=frame
        # Only count troops in the assembly area. Support-only production
        # cannot keep the clock alive while the combat line stops growing.
        shooters=sum(not profile(u['type']).roles.isdisjoint(('inf','armor','siege'))
                     and u['type'] not in ('TELE','DISK') for u in pool.values())
        if shooters>=self.best+3:
            self.best=shooters
            self.grew=frame
        workers=lines=0
        yard=False
        self.local=0
        for u in s['objects']:
            if (u.get('hp',0)<=0 or u.get('constructing') or not u.get('cell')
                    or dist(home,u['cell'])>36):
                continue
            if u['side']==2 and u['kind'] in (0,1,2) and dist(home,u['cell'])<=24:
                self.local+=int(not profile(u['type']).roles.isdisjoint(('inf','armor','siege')))
            if u['side']!=0 or u['kind']!=3 or u.get('shared'):
                continue
            t=u['type']
            yard|=t in TYPES['yard'] or bool(u.get('yard'))
            if t in TYPES['factory'] or t in TYPES['barracks']:
                workers+=1
        active={}
        for name in ('Infantry','Vehicle'):
            head=s.get('factories',{}).get(name) or {}
            if t:=head.get('type'):
                lines+=1
                if profile(t).roles.isdisjoint(('inf','armor','siege')):
                    continue
                active[name]=(t,head.get('progress'),head.get('queued'))
                if self.queue.get(name)!=active[name]:
                    self.working=frame
        self.queue=active
        # A surviving army with no prospect of rebuilding must still be
        # able to attack. A queue entry only signals supply, never a unit.
        funded=yard and (s.get('money') or 0)>=1200 and s.get('buildable')
        self.capacity=max(lines,workers if lines or funded else 0)
        self.ready=bool(self.capacity)
        self.age=frame-self.started if self.started is not None else 0
        self.stalled=frame-self.grew
        self.training=frame-self.working<480

    def places(self,n,minimum):
        if not self.ready:
            # A pre-positioned army may have no working factory. Keep a
            # squad for home defence, not a quarter of a very large column.
            reserve=min(10,max(6,ceil(n/4))) if minimum>=18 else max(3,n//5)
            return min(128,n-max(reserve,ceil(n/9),min(n//3,self.local*2)))
        # Other controllers already reserved their garrison, scouts and
        # specialists. Keep a mobile reserve which grows with nearby pressure.
        reserve=max(6 if minimum>=18 else 3,ceil(n/9),min(n//3,self.local*2))
        return min(256,n-reserve)

    def enlist(self,units):
        """Freeze entry health per ID; late joiners are counted exactly once."""
        for u in units:
            self.roster.setdefault(u['id'],{k:u.get(k) for k in ('type','kind','hp','max')})
        self.quality.update(strength(self.roster.values()))

    def ahead(self,own,arrived,elapsed):
        """Give a real armour screen a short chance to catch up at assembly."""
        if not self.ready or elapsed>=320 or self.quality.get('前排装甲',0)<3:
            return True
        from force_plan import hull
        screen={i:u['hp'] for i,u in own.items() if u.get('kind')==1 and hull(u['type'])}
        return sum(v for i,v in screen.items() if i in arrived)*5>=sum(screen.values())*3

    def hold(self,s,team,target,area,lessons):
        self.roster.clear()
        self.quality={}
        self.enlist(u for u in s['objects'] if u['id'] in team and u.get('side')==0)
        q=self.quality
        center=area.get('center') if area else None
        units=towers=0
        enemies=[]
        for u in s['objects']:
            if (u['side']!=2 or (u.get('hp') or 0)<=0 or u.get('constructing')
                    or not u.get('cell') or (dist(u['cell'],target['cell'])>22
                    and (not center or dist(u['cell'],center)>18))):
                continue
            if u['kind']==3:
                towers+=int(bool(GUNS.get(u['type'],(0,))[0]) and bool(u.get('Online',1)))
            elif u['kind'] in (0,1,2) and not profile(u['type']).roles.isdisjoint(('inf','armor','siege')):
                units+=1
                enemies.append(u)
        failed=[]
        losses=0
        for row in lessons:
            if dist(target['cell'],row['cell'])>30 and (not center or dist(center,row['cell'])>22):
                continue
            previous=row['summary']
            if previous.get('原因') not in ('目标守军过强','兵力损失过大','缺防空掩护'):
                continue
            before,left=previous['出发与剩余']
            losses+=int(previous['原因']=='兵力损失过大' or left*3<=before*2)
            # Do not multiply a previous light-infantry head count twice.
            failed.append(previous.get('兵力质量',{}).get('折算战力') or before)
        base=28+min(36,6*self.capacity)
        raid=(s.get('_doctrine') or {}).get('maneuver')=='突袭' and not towers and units<=4
        if raid:
            base=28
        threat=max(units,strength(enemies)['折算战力'])
        goal=max(base,ceil(threat*1.3)+towers*4+12)
        # A healthy direct-fire tank per six troops is a useful screen, not
        # a requirement. More light troops can compensate for its absence.
        light=q['轻装占比']/100
        gap=max(0,1-q['前排有效血量']/max(1,q['人数']*50))
        pressure=min(1,(units+4*towers)/30)
        if not raid or failed:
            goal=ceil(goal*(1+gap*(.12*light+.10*pressure+.05*min(2,losses))))
        if failed:
            goal=max(goal,ceil(1.35*max(failed))+6)
        goal=min(160,goal)
        # The queue may be advancing normally on one slow heavy tank.
        # Relax gradually, never interpreting a clock tick as an extra unit.
        # The separate checks for air cover, overmatch and roles still apply.
        if self.age>=2880:
            goal=max(min(48,base),ceil(goal*.75))
        if self.stalled>=960 and not self.training:
            goal=max(28,ceil(goal*.6))
        self.count=len(team)
        average=q['折算战力']/max(1,q['人数'])
        self.goal=min(256,max(min(base,goal),ceil(goal/max(.5,average))))
        # This is a sizing choice within the autonomous wave only. Neither
        # the player's all-army controller nor a stranded force waits on it.
        release=(not self.ready or self.stalled>=1800 and not self.training
                 or self.stalled>=3600 or self.age>=7200)
        wait=self.count<self.goal and not release
        note=('轻装扩编' if wait and light>=.5 else '等装甲或增援' if wait and gap>.5
              else '补足主力' if wait else '现有兵力出发' if self.count<self.goal else '兵力达标')
        q.update(敌军=units,地防=towers,近期重损=losses,目标战力=goal,建议人数=self.goal,决策=note)
        if wait:
            return f'主力可出动{self.count}/{self.goal}，{note}'
        return ''
