"""Reserve an actual fighting vehicle for an actual bunker, not a cargo slot."""
from dataclasses import dataclass
from math import dist

from unit_roles import profile
from upgrade_slots import mo_rules


def fort(code):
    return mo_rules().get(code.lower(),{}).get('bunker') in ('yes','1','true')


def own(u):
    return (u.get('side')==0 and not u.get('shared') and u.get('cell')
            and (u.get('hp') or 0)>0 and not u.get('constructing')
            and not u.get('mind_controlled') and not u.get('MindControlled'))


def eligible(u):
    if (not own(u) or u['kind']!=1 or u.get('bunkerable') is not True
            or u.get('bunker_id') or u.get('PassengerCount') or u.get('deployed')
            or u.get('iron_curtain_frames') or u.get('Ammo')==0
            or u['hp']*2 < (u.get('max') or 1)):
        return False
    p=profile(u['type'])
    return (not p.air and not p.roles & {'miner','special','support','scout'}
            and bool(p.roles & {'armor','inf','aa'}))


def idle(u):
    return (not u.get('target') and not u.get('TargetInRange') and not u.get('moving')
            and u.get('mission') in (0,5,11,13)
            and (not u.get('destination') or dist(u['destination'],u['cell'])<=2))


def room(s,posts,centres):
    # No implicit zero for a legacy observation. Don't add unserviceable
    # shells, but an isolated old outpost must not freeze a second base.
    denied=set(s.get('_post_busy',()))
    tanks=[u for u in s['objects'] if eligible(u) and idle(u) and u['id'] not in denied]
    if not tanks:
        return '无空闲可驻坦克，先保留机动火力'
    if not centres:
        centres=[tanks[0]['cell']]
    for c in centres:
        near=[p for p in posts if p.get('cell') and dist(p['cell'],c)<=24]
        if any(not p.get('bunker_occupant') or p.get('constructing') for p in near):
            continue
        nearby=[u for u in tanks if dist(u['cell'],c)<=24]
        pressured=any(e.get('side')==2 and e.get('kind') in (0,1) and e.get('cell')
                      and dist(e['cell'],c)<=22 for e in s['objects'])
        if nearby and (not near or pressured or len(nearby)>=len(near)+2):
            return ''
    return '先补已有空堡，或调回可驻坦克'


@dataclass
class Trip:
    post:int
    sent:int
    progress:int
    gap:float


class TankPosts:
    def __init__(self):
        self.jobs={}
        self.loaded={}
        self.cool={}
        self.exits={}
        self.wait={}
        self.posts={}
        self.tanks={}
        self.frame=-1
        self.seat=None

    @property
    def reserved(self):
        return set(self.jobs)|set(self.loaded)|set(self.exits)

    @property
    def targets(self):
        return set(self.loaded.values())|{j.post for j in self.jobs.values()}

    def summary(self):
        if not self.posts:
            return {}
        known=[u for u in self.posts.values() if type(u.get('bunker_occupant'))==int]
        count=sum(bool(u['bunker_occupant']) for u in known)
        out=dict(总数=len(self.posts),已驻车=count,进驻途中=len(self.jobs),
                 可进=sum(u.get('bunker_open') is True and u['id'] not in self.targets for u in known))
        if len(known)<len(self.posts):
            out['状态未知']=len(self.posts)-len(known)
        if self.exits:
            out['正在撤出']=len(self.exits)
        return out

    def observe(self,s):
        seat=(s.get('session'),s.get('house'))
        now=s['frame']
        if self.seat!=seat or now<self.frame:
            self.__init__()
        self.seat,self.frame=seat,now
        self.posts={u['id']:u for u in s['objects'] if u['kind']==3 and own(u)
                    and ('bunker_occupant' in u or fort(u['type']))}
        self.tanks={u['id']:u for u in s['objects'] if u['kind']==1 and own(u)}
        self.loaded={i:u['bunker_id'] for i,u in self.tanks.items() if u.get('bunker_id')}
        self.loaded.update({p['bunker_occupant']:i for i,p in self.posts.items()
                            if p.get('bunker_occupant') in self.tanks})
        self.cool={k:t for k,t in self.cool.items() if t>now}
        self.wait={k:t for k,t in self.wait.items() if t>now}
        for i,sent in list(self.exits.items()):
            if i not in self.loaded or now-sent>=160:
                self.wait[i]=now+(64 if i in self.loaded else 480)
                del self.exits[i]
        for i,j in list(self.jobs.items()):
            p=self.posts.get(j.post)
            u=self.tanks.get(i)
            if not u or not p or p.get('bunker_occupant') or i in self.loaded:
                del self.jobs[i]
                continue
            d=dist(u['cell'],p['cell'])
            if d<j.gap-.5:
                j.progress,j.gap=now,d
            # Give the animation and the admission radio handshake time. Never
            # resend into a reserved dock just because cargo is still zero.
            if now-j.progress>=(320 if d<=3 else 168) or now-j.sent>640:
                self.cool[i,j.post]=now+480
                del self.jobs[i]

    def receipt(self,orders,ack,frame):
        codes=ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if n<len(codes) and codes[n]=='Ok':
                continue
            for i in a.get('units',()):
                j=self.jobs.get(i)
                if a['op']=='enter' and j and j.sent==frame and j.post==a.get('target'):
                    del self.jobs[i]
                    self.cool[i,j.post]=frame+256
                if a['op']=='deploy' and self.exits.get(i)==frame:
                    del self.exits[i]
                    self.wait[i]=frame+160

    def advance(self,s,protected=(),blocked=(),orders=(),limit=8,*,assault=False):
        from player_tools import ready
        if self.seat!=(s.get('session'),s.get('house')) or self.frame!=s['frame']:
            self.observe(s)
        if not ready(s):
            self.jobs.clear()
            return []
        now=self.frame
        busy=set(protected)|{i for a in orders for i in a.get('units',())}
        busy.update(a.get('target') for a in orders if a['op']=='enter')
        for i,j in list(self.jobs.items()):
            if i in busy or j.post in busy or assault:
                del self.jobs[i]
        if not self.posts or limit<=0:
            return []
        out=[]
        for i,b in self.loaded.items():
            tank=self.tanks[i]
            post=self.posts.get(b)
            info=tank.get('deployment') or {}
            if (i in busy or i in self.exits or i in self.wait or not post
                    or not info.get('bunker') or not info.get('allowed')):
                continue
            if assault or post['hp']*4<(post.get('max') or 1):
                self.exits[i]=now
                out.append(dict(op='deploy',units=[i]))
                if len(out)>=limit:
                    return out
        if assault:
            return out
        posts={i:u for i,u in self.posts.items() if i not in self.targets and i not in busy
               and u.get('bunker_open') is True and u.get('bunker_occupant')==0
               and u.get('mission') not in (16,18,19) and u['hp']*2>=(u.get('max') or 1)}
        if not posts:
            return out
        free={i:u for i,u in self.tanks.items() if i not in busy and i not in self.reserved
              and i not in self.wait and eligible(u) and idle(u)}
        if not free:
            return out
        enemies=[e for e in s['objects'] if e['side']==2 and e.get('cell') and e['kind']!=3
                 and (e.get('hp') or 0)>0]
        pairs=[]
        for b,p in posts.items():
            threats=[e for e in enemies if dist(e['cell'],p['cell'])<=16]
            roles={'aa' if e['kind']==2 or profile(e['type']).air else
                   'inf' if e['kind']==0 else 'armor' for e in threats}
            for i,u in free.items():
                d=dist(u['cell'],p['cell'])
                if d>20 or (i,b) in self.cool:
                    continue
                if any(dist(u['cell'],e['cell'])+2<d and dist(e['cell'],p['cell'])+2<d
                       for e in threats):
                    continue
                match=bool(roles & profile(u['type']).roles)
                pairs.append((not match,not threats,d,b,i))
        taken=set()
        # Do not turn a whole mobile column into stationary guns when
        # inheriting a field of empty bunkers. Deal with threatened posts first.
        cap=max(1,(len(free)+len(self.jobs)+len(self.loaded))//2)
        for _,quiet,d,b,i in sorted(pairs):
            if i not in free or b in taken:
                continue
            if quiet and len(self.loaded)+len(self.jobs)>=cap:
                continue
            self.jobs[i]=Trip(b,now,now,d)
            taken.add(b)
            del free[i]
            out.append(dict(op='enter',units=[i],target=b))
            if len(out)>=limit:
                break
        return out
