"""One player-requested MCV trip. Output native orders, never model coordinates."""
from math import dist

from battle_map import Grid
from mission_intel import YARDS, is_mcv
from player_tools import ready


def _vehicle(u):
    cap = u.get('deployment') or {}
    # The decoy MCV (XPCV) and transforms into non-yards cannot start a base.
    return (u['side']==0 and (u.get('hp') or 0)>0 and is_mcv(u)
            and not u.get('deployed') and not cap.get('toggle') and u['type']!='XPCV'
            and bool(cap.get('into')) and (cap.get('yard') or cap['into'] in YARDS))


class BaseRoute:
    """Reserve uid against competing orders. Call with issue=False when unable
    to send. Returned orders go directly through send/OutcomeTracker, never
    through the model's percent-to-cell translator a second time.
    """
    def __init__(self, target, deploy=True):
        self.target = list(target)
        self.deploy = deploy
        self.uid = None
        self.yard_id = None
        self.done = self.failed = False
        self.status = '等待己方基地车'
        self.seat = self.goal = self.into = None
        self.last = -1
        self.missing = self.placed = self.first = self.waiting = None
        self.destination = self.best = None
        self.progress = self.sent = -1
        self.blocked = set()

    def _end(self, success, text):
        self.done, self.failed = success, not success
        self.status = text
        return []

    def _choose(self, s, u):
        """Preview sites are lift-adjusted legal centers, not building anchors.
        Distant previews around the departure point are deliberately ignored.
        """
        here = u['cell']
        cap = u['deployment']
        def available(c):
            return tuple(c) not in self.blocked and c!=here and dist(c,self.goal)<=8
        previews = [c for c in cap.get('sites',()) if available(c)]
        if self.deploy and previews and dist(here,self.goal)<=10:
            return min(previews,key=lambda c:(dist(c,self.goal),dist(c,here)))
        terrain = (s.get('survey') or {}).get('terrain',())
        known = {tuple(r[:2]):r for r in terrain if len(r)>=9 and dist(r[:2],self.goal)<=8}
        occupied = {tuple(o['cell']) for o in s['objects'] if o['kind']==3}
        def clear(c):
            if not available(c) or tuple(c) in occupied:
                return False
            row = known.get(tuple(c))
            return not row or (not row[6] and row[8]!=0 and (not self.deploy or not row[5]))
        if clear(self.goal):
            return self.goal
        samples = [r[:2] for r in known.values() if r[8]==1 and clear(r[:2])]
        if samples:
            return min(samples,key=lambda c:(bool(known[tuple(c)][4]),dist(c,self.goal),dist(c,here)))
        # Sparse surveys may miss every nearby cell. Approach another nearby
        # point, then recheck Deployment on arrival. Never assume it is buildable.
        for radius in (2,4,6):
            offsets = [(radius,0),(0,radius),(-radius,0),(0,-radius)]
            candidates = [[self.goal[0]+x,self.goal[1]+y] for x,y in offsets]
            valid = [c for c in candidates if clear(c) and self.grid.raw(self.grid.percent(c))==c]
            if valid:
                return min(valid,key=lambda c:dist(c,here))
        return None

    def advance(self, s, grid, issue=True):
        if self.done or self.failed:
            return []
        now = s['frame']
        seat = (s.get('session'),s.get('house'))
        if self.seat is not None and (seat!=self.seat or now<self.last):
            return self._end(False,'对局或席位已变化')
        self.seat, self.last = seat, now
        if not ready(s):
            self.status = '等待本地AI席位可用'
            return []
        if self.goal is None:
            if not grid:
                self.status = '等待地图坐标'
                return []
            self.grid = Grid(**grid['bounds']) if isinstance(grid,dict) else grid
            self.goal = self.grid.raw(self.target)
        if self.uid is None:
            choices = [o for o in s['objects'] if _vehicle(o) and o['id'] not in s.get('deploy_pending',())]
            if not choices:
                self.status = '等待己方基地车'
                return []
            u = min(choices,key=lambda o:(dist(o['cell'],self.goal),o['id']))
            self.uid, self.into = u['id'],u['deployment']['into']
            self.first = now
        else:
            u = next((o for o in s['objects'] if o['id']==self.uid and _vehicle(o)
                      and o['deployment']['into']==self.into),None)
        if self.placed:
            frame,cell,old = self.placed
            yard = next((o for o in s['objects'] if o['side']==0 and o['kind']==3
                         and o['type']==self.into and o['id'] not in old
                         and dist(o['cell'],cell)<=4 and ((o.get('hp') or 0)>0 or o.get('constructing'))),None)
            if yard:
                if not yard.get('constructing') and yard['hp']>0:
                    self.yard_id = yard['id']
                    return self._end(True,'已确认目标附近新增己方建造厂')
                if now-frame>900:
                    return self._end(False,'建造厂长时间未完成')
                self.status = '新建造厂正在展开'
                return []
            if u is None:
                if now-frame>=300:
                    return self._end(False,'展开后未观察到新建造厂')
                self.status = '等待展开动画及建造厂确认'
                return []
            if now-frame<144 and self.uid not in s.get('deploy_stalled',()):
                self.status = '等待展开结果'
                return []
            self.blocked.add(tuple(cell))
            self.placed = None
            self.destination = None
        if u is None:
            if self.missing is None:
                self.missing = now
            if now-self.missing>=64:
                return self._end(False,'原基地车已不在可控列表')
            self.status = '暂未观察到原基地车'
            return []
        self.missing = None
        if len(self.blocked)>=12 or now-self.first>5400:
            return self._end(False,'目标附近持续受阻，未能安全展开或抵达')
        if self.uid in s.get('deploy_pending',()):
            self.status = '等待已提交的展开指令'
            return []
        here,cap = u['cell'],u['deployment']
        moving = u.get('moving') or u.get('destination')
        if not self.destination and moving and (u.get('destination')==self.goal or dist(here,self.goal)<=1.5):
            self.destination = self.goal
            self.progress, self.best = now,dist(here,self.goal)
        if self.destination:
            remaining = dist(here,self.destination)
            if remaining<self.best:
                self.progress,self.best = now,remaining
            if moving or remaining>1.5:
                if now-self.progress<144 and (moving or now-self.sent<48):
                    self.status = '基地车前往目标附近'
                    return []
                if moving and remaining<=1.5:
                    # A stale destination prevents deploy even after arrival.
                    self.status = '等待基地车停稳'
                    if now-self.progress>=432:
                        return self._end(False,'基地车无法停稳，未展开')
                    if issue and now-self.sent>=144:
                        self.sent = now
                        return [dict(op='stop',units=[self.uid])]
                    return []
                self.blocked.add(tuple(self.destination))
                self.destination = None
        near = dist(here,self.goal)<=1.5 or (self.destination and dist(here,self.destination)<=1.5
                                             and dist(here,self.goal)<=8)
        if near and not moving:
            if not self.deploy:
                return self._end(True,'基地车已到达指定位置附近')
            if (cap.get('site_ok') and self.uid not in s.get('deploy_stalled',())
                    and tuple(here) not in self.blocked):
                busy = (self.into in s.get('reserved_buildings',())
                        or any(f.get('type')==self.into for f in s.get('factories',{}).values()))
                self.status = '等待基地车满足展开条件'
                if cap.get('allowed') and not busy:
                    if issue:
                        old = {o['id'] for o in s['objects'] if o['kind']==3}
                        self.placed = (now,list(here),old)
                        self.status = '已请求在目标附近展开'
                        return [dict(op='deploy',units=[self.uid])]
                    return []
                if self.waiting is None:
                    self.waiting = now
                if now-self.waiting<144 or busy:
                    return []
            self.blocked.add(tuple(here))
        target = self._choose(s,u)
        if not target:
            self.status = '等待目标附近出现可用落点'
            return []
        self.status = '基地车绕行选址' if self.blocked or target!=self.goal else '基地车前往目标'
        if not issue:
            return []
        self.waiting = None
        self.destination = list(target)
        self.best = dist(here,target)
        self.progress = self.sent = now
        return [dict(op='move',units=[self.uid],cell=list(target))]
