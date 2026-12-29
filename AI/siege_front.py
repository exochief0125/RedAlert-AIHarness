"""MO breach assignments. A passing enemy changes the screen, not the siege order."""
from math import dist

from area_combat import PRODUCTION
from defense_layout import GUNS
from siege_supply import siege_range, fire_group


class SiegeFront:
    def __init__(self):
        self.mark=None
        self.assigned=set()
        self.gain=-10000
        self.last_breach=-10000
        self.contact=-10000
        self.losses={}
        self.cover={}
        self.history={}
        self.guns=0
        self.hit_factory=False
        self.selected=-10000
        self.last_hit=-10000
        self.engaged=False
        self.blocked={}

    def summary(self,project,phase):
        if phase=='回撤':
            return {'断后':len(self.cover)} if self.cover else {}
        result={'远程攻城':self.guns} if self.guns else {}
        if self.mark and self.assigned:
            result['攻坚点']=[self.mark['type'],project(self.mark['cell']),len(self.assigned)]
            result['集火任务']='集中拆生产线' if self.mark['type'] in PRODUCTION else '清除挡路火力'
        return result

    def observe(self,s,front,team,jobs,goal,protected,phase):
        """Keep the first sector objective. Engage a battery blocking access
        to it, or a nearby producer, without changing the column's route.
        """
        now=s['frame']
        line=front.line
        self.guns=sum(bool(fire_group(u['type'])) for u in team.values())
        self.assigned.clear()
        # Loss of a roster slot is not evidence of a death. Fired-on and
        # damage are distinct events: only record actual deaths here.
        for e in s.get('events',()):
            if e.get('kind')=='killed' and e.get('unit') in jobs:
                self.losses[e['unit']]=e.get('frame',now)
        if not line or phase not in ('推进','攻坚'):
            self.mark=None
            return
        old=self.mark
        producers=[]
        batteries=[]
        shooters={a.get('target') for a in team.values()
                  if a.get('target') and (a.get('TargetInRange') or a.get('CanFireAtTarget'))}
        self.blocked={uid:end for uid,end in self.blocked.items() if end>now}
        self.mark=None
        last_hp=self.history
        self.history={}
        # A freshly destroyed producer leaves no current target to test.
        # Support the next local assignment through the gap between volleys.
        if (old and old['id'] not in protected and now-self.last_hit<=96
                and not any(o['id']==old['id'] and o.get('hp') for o in s['objects'])):
            self.last_breach=now
        for u in s['objects']:
            if (u['side']!=2 or u['kind']!=3 or u['id'] in protected or u.get('shared')
                    or u.get('constructing') or not u.get('hp')):
                continue
            code=u['type']
            ground=GUNS.get(code,(0,))[0]
            d=dist(u['cell'],line)
            if d>24 or (not ground and code not in PRODUCTION):
                continue
            # Do not chase a tower in a different base. A battery firing
            # across our route counts even if it lies outside the target zone.
            firing=u['id'] in front.sources
            if not front.in_reach(u) and not (ground and (firing or d<=ground+3)):
                continue
            same=bool(old and old['id']==u['id'])
            if ground and not (same or firing or d<=ground+8 or u['id']==goal['id']):
                continue
            if not ground and d>18 and not same:
                continue
            self.history[u['id']]=u['hp']
            hit=last_hp.get(u['id'],0)>u['hp']
            # One attack order per battery. A newly visible tower does not
            # cancel a salvo against a production building, even after a repair.
            fraction=u['hp']/max(1,u.get('max') or u['hp'])
            firing_at=u['id'] in shooters
            if same and hit and firing_at:
                self.last_hit=self.gain=now
                self.hit_factory |= code in PRODUCTION
            if same:
                self.engaged |= firing_at
                # No progress through several volleys: allow a different
                # local target. Never keep cycling between inaccessible IDs.
                if now-max(self.selected,self.last_hit)>=224:
                    self.blocked[u['id']]=now+320
                elif self.engaged or fraction<=.4:
                    self.mark=u
            if code in PRODUCTION:
                # Prefer reachable production on the near edge over a
                # construction yard behind an entire second line of defence.
                rank=(not firing_at, d>12, u['id']!=goal['id'],d,fraction,u['id'])
                producers.append((rank,u))
            else:
                # Only clear an actual obstacle in the line of advance. Do
                # not take a detour to a silent gun guarding another entrance.
                forward=dist(u['cell'],goal['cell'])<=dist(line,goal['cell'])+3
                if firing or same or u['id']==goal['id'] or d<=ground+3 or (forward and d<=ground+8):
                    batteries.append(((not firing,not same,d-min(ground,8),fraction,u['id']),u))
        def pick(items):
            return min((pair for pair in items if pair[1]['id'] not in self.blocked),
                       key=lambda x:x[0],default=(None,None))[1]
        producer=pick(producers)
        if producer:
            # An outer gun that can reach one straggler must not pull the
            # artillery away from the rest of a column already inside a base.
            near=dist(producer['cell'],line)
            batteries=[pair for pair in batteries
                       if dist(pair[1]['cell'],line)<=max(GUNS[pair[1]['type']][0]+2,near+2)]
        tower=pick(batteries)
        if self.mark is None:
            # Clear the guns on the approach as one phase. After landing
            # hits on production, don't peel off to hunt more turrets.
            if self.hit_factory:
                self.mark=producer or (tower if goal['type'] not in PRODUCTION else None)
            else:
                self.mark=tower or producer
        if self.mark is None:
            self.engaged=False
            return
        mark=self.mark
        if not old or mark['id']!=old['id']:
            self.selected=now
            self.last_hit=-10000
            self.engaged=mark['id'] in shooters
        if mark['id'] in shooters and last_hp.get(mark['id'],0)>mark['hp']:
            self.last_hit=self.gain=now
            self.hit_factory |= mark['type'] in PRODUCTION
        for uid,u in team.items():
            code=u['type']
            if u.get('Ammo')==0 or (jobs[uid]=='control' and code!='TELE'):
                continue
            reach=siege_range(code)
            if reach<=0 and jobs[uid]!='siege':
                continue
            # Limit approach distance for ordinary breachers; the escort
            # fights units. A barrage unit can fire from farther behind.
            distance=dist(u['cell'],mark['cell'])
            already=u.get('target')==mark['id'] and (u.get('TargetInRange') or u.get('CanFireAtTarget'))
            if not already and distance>max(6,reach)+4:
                continue
            if (front.pivot and jobs[uid]!='siege' and not fire_group(code)
                    and not already and not GUNS.get(mark['type'],(0,))[0]):
                continue
            self.assigned.add(uid)
            if already:
                self.contact=now

    def sustaining(self,frame,team,goal):
        """Allow a real ongoing breach to outlive a count-based abort.
        Never maintain it solely because the destination is still alive.
        """
        # Once production goes quiet, don't spend the battered column on
        # unrelated AA, power and outlying turrets. Fog is not proof of a kill.
        if self.hit_factory and goal['type'] not in PRODUCTION:
            return False
        recent=sum(t>=frame-96 for t in self.losses.values())
        if recent*2>=len(team) and (not self.mark or self.mark['hp']>.2*(self.mark.get('max') or 1)):
            return False
        if frame-self.last_breach<=216 and goal['kind']==3 and (
                self.assigned or self.guns or any(siege_range(u['type']) for u in team.values())):
            return True
        return (bool(self.mark and self.assigned) and frame-self.contact<=96
                and frame-self.gain<=144)

    def screen(self,frame,team,reason):
        """Let healthy shooters cover the first withdrawal, never walk
        toward a target on retreat. Release them after firing or a short bound.
        """
        self.cover.clear()
        if reason not in ('兵力损失过大','目标守军过强','关键兵种不足','产线失联后整队'):
            return
        eligible=[i for i,u in team.items() if u.get('target') and u.get('TargetInRange')
                  and u.get('WeaponReady') and u['hp']*2>=(u.get('max') or 1)]
        eligible.sort(key=lambda i:(i not in self.assigned,-team[i]['hp'],i))
        for i in eligible[:len(team)//3]:
            self.cover[i]=(team[i]['target'],frame+48)

    def holding(self,frame,team):
        self.cover={i:(t,end) for i,(t,end) in self.cover.items() if frame<end and i in team
                    and team[i].get('target')==t and team[i].get('TargetInRange')
                    and team[i].get('WeaponReady') and team[i]['hp']*2>=(team[i].get('max') or 1)}
        return self.cover
