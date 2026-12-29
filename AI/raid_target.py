"""Seat-local building contacts and reconnaissance. No hidden map-object reads."""
from functools import lru_cache
from copy import deepcopy
from math import dist

from battle_map import region as zone
from economy import POWER, REFINERIES, VEHICLE_PLANTS
from mission_intel import YARDS

# MO 3.3.6 real, capturable structures. No decoys, upgrades or GAROD.
TYPES = {
    'yard': YARDS,
    'factory': VEHICLE_PLANTS,
    'power': (POWER - {'GAROD'}) | {'YAPOWRB','CAPOWR','CAPOWR2','CANRCT'},
    'barracks': {b+suffix for b in ('GAPILE','NAHAND','YABRCK','FABARR') for suffix in ('','B')},
    'refinery': set(REFINERIES) | {'CAREFN'},
    'oil': {'CAOILD'},
    'tech': {'GATECH','NATECHC','NATECHR','NATEK','YATECH','FACYBR','FACLDP','FANANO'},
}
KNOWN = set().union(*TYPES.values())
MAX_AGE = 5400  # Same recheck horizon as MissionMemory.lost_sites.


@lru_cache(maxsize=512)
def eligible_structure(t):
    """Last visible hostile military buildings, excluding scenery and decoys."""
    from upgrade_slots import mo_rules
    rules=mo_rules()
    code=t.lower()
    row=rules.get(code,{})
    owners=set(row.get('owner','').split(',')) & set(rules.get('countries',{}).values())
    return bool(row and code in rules.get('buildingtypes',{}).values()
                and owners-{'neutral','special'} and not row.get('powersupbuilding')
                and not row.get('fakeof') and row.get('category')!='civilian'
                and row.get('selectable') not in ('no','false','0')
                and not any(row.get(k) in ('yes','true','1')
                            for k in ('insignificant','wall','needsengineer','civilian')))


class TargetBook:
    def __init__(self,grid):
        self.grid=grid
        self.contacts={}
        self.seat=None
        self.frame=-1

    def observe(self,s):
        now=s['frame']
        seat=(s.get('session'),s.get('house'))
        if seat!=self.seat or now<self.frame:
            self.contacts.clear()
        self.seat,self.frame=seat,now
        for event in s.get('events',()):
            if event.get('kind')=='killed':
                self.contacts.pop(event.get('unit'),None)
        live=set()
        nearby=[]
        for u in s['objects']:
            uid=u['id']
            if u['side']==0 and (u.get('hp') or 0)>0 and u.get('cell'):
                nearby.append(u['cell'])
            if (u.get('kind')!=3 or u.get('type') not in KNOWN or not u.get('cell')
                    or (u.get('hp') or 0)<=0 or u.get('constructing')
                    or not (u['side']==2 or (u['side']==3 and u['type']=='CAOILD'))):
                # An observed capture, conversion, or allied acquisition
                # immediately invalidates this building as an attack target.
                self.contacts.pop(uid,None)
                continue
            live.add(uid)
            self.contacts[uid]=dict(u,cell=list(u['cell']),last_seen=now,current=not u.get('shared'))
        for uid,u in list(self.contacts.items()):
            if uid in live:
                continue
            u['current']=False
            # Retire an unconfirmed contact when a scout has revisited the
            # site. Explored terrain alone is not evidence of current sight.
            if now-u['last_seen']>MAX_AGE or any(dist(c,u['cell'])<=3 for c in nearby):
                del self.contacts[uid]

    def _sync(self,s):
        if s['frame']!=self.frame or (s.get('session'),s.get('house'))!=self.seat:
            self.observe(s)

    def choose(self,s,kind,region=(),anchor=None):
        """Only current=True can be addressed by ID. Shared and old sightings guide travel."""
        self._sync(s)
        if region and not self.grid:
            return None
        codes=TYPES.get(kind,())
        if not anchor:
            anchor=next((u['cell'] for u in s['objects'] if u['side']==0
                         and u.get('type') in YARDS and (u.get('hp') or 0)>0),None)
        def key(u):
            c=u['cell']
            return (not u['current'],self.frame-u['last_seen'],
                    dist(self.grid.percent(c),region) if region else 0,
                    dist(c,anchor) if anchor else 0,u['id'])
        options=(u for u in self.contacts.values() if u['type'] in codes and
                 (not region or zone(self.grid.percent(u['cell']))==zone(region)))
        return deepcopy(min(options,key=key,default=None))

    def scout_cell(self,s,region=(),anchor=None,skip=()):
        """Choose one raw cell at the shroud edge, biased toward observed hostile bases."""
        self._sync(s)
        if not self.grid:
            return None
        survey=s.get('survey') or {}
        step=survey.get('stride') or 8
        explored=set(map(tuple,survey.get('explored',())))
        blocked={tuple(r[:2]) for r in survey.get('terrain',())
                 if len(r)>=9 and (r[6] or (r[7]==0 and r[8]==0))}
        visited=set(map(tuple,skip))
        focus=self.grid.raw(list(region)) if region else None
        # An oil well on its own is weak evidence of an enemy base.
        bases=[u['cell'] for u in self.contacts.values() if u['type']!='CAOILD']
        def usable(c):
            return (tuple(c) not in blocked and tuple(c) not in visited
                    and (not anchor or dist(c,anchor)>2)
                    and self.grid.raw(self.grid.percent(c))==list(c))
        def frontier(c):
            x,y=c
            return any(p in explored and p not in blocked for p in
                       ((x-step,y),(x+step,y),(x,y-step),(x,y+step)))
        def rank(c):
            travel=dist(c,anchor) if anchor else 0
            clue=min((dist(c,p) for p in bases),default=0)
            return (bool(region and zone(self.grid.percent(c))!=zone(region)),
                    not frontier(c), (dist(c,focus) if focus else clue)+travel*.18,
                    travel,c[0],c[1])
        unknown=[c for c in survey.get('unknown',()) if usable(c) and tuple(c) not in explored]
        if unknown:
            return list(min(unknown,key=rank))
        # A fully revealed map can still contain old contacts. Only revisit
        # observed cells, never read hidden objects from the map or save file.
        candidates=[u['cell'] for u in self.contacts.values() if not u['current']]
        if focus and not explored:
            candidates.append(focus)
        valid=[c for c in candidates if usable(c) and
               (not region or zone(self.grid.percent(c))==zone(region))]
        return list(min(valid,key=rank)) if valid else None
