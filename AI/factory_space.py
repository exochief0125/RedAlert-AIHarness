"""Ground production geometry. Cells are raw VERA NW origins, not screen centres."""
from functools import lru_cache
from pathlib import Path
import re
import struct

from upgrade_slots import mo_rules


_VEHICLES={'GAWEAP','NAWEAP','YAWEAP','FAWEAP','NAFIST'}
# building_dock.rs: preferred flag offset, then nearby alternate dock cells.
_DOORS={
    'GAPILE': ((1,2),(0,2),(2,2),(1,3)),
    'NAHAND': ((2,2),(1,2),(2,1),(0,2),(3,3)),
    'YABRCK': ((2,1),(2,0),(2,2),(0,3),(1,3),(3,1)),
    # NACLON uses Image=YACLON and YuriBarracks=yes. A blocked clone
    # exit can discard the copy, so keep the flag and its apron free.
    'YACLON': ((2,1),(2,0),(2,2),(0,2),(1,2),(3,1)),
    'FABARR': ((2,2),(2,1),(2,3),(0,4),(1,4),(3,2)),
}
# 5x3 foundation_exit_pair(10) - (1,0) is the track head, inside
# the foundation. Leave the two cells beyond the gate and turning room.
_TRACK=((4,1),(5,1),(6,1),(5,0),(5,2),(6,0),(6,2),(7,1))
_FALLBACK={
    **{t:(5,3) for t in _VEHICLES},
    'GAPILE':(3,2),'NAHAND':(2,2),'YABRCK':(2,3),'FABARR':(2,4),
    **{t:(4,4) for t in ('GACNST','NACNST','YACNST','FACNST')},
    **{t:(4,3) for t in ('GAREFN','NAREFN','YARIREFN','FAREFN')},
    'GAPOWR':(2,2),'NAPOWR':(3,2),'YAPOWR':(2,2),'FATRAP':(3,3),'YACLON':(2,2),
}


def _rect(w,h):
    return tuple((x,y) for y in range(h) for x in range(w))


@lru_cache(maxsize=1)
def _foundations():
    """Read only Foundation entries of MO 3.3.6 ARTMO.INI. No extraction."""
    source=Path(__file__).resolve().parents[1]/'Client'/'expandmo99.mix'
    try:
        with source.open('rb') as f:
            flags,n,_=struct.unpack('<IHI',f.read(10))
            if flags or n!=30:
                return {}
            for key,offset,size in struct.iter_unpack('<III',f.read(12*n)):
                if key==0x062DC483 and 0<size<=4_000_000:
                    f.seek(10+12*n+offset)
                    text=f.read(size).decode('latin1')
                    break
            else:
                return {}
    except (OSError,struct.error):
        return {}
    shapes={}
    for section in text.split('[')[1:]:
        name,_,body=section.partition(']')
        m=re.search(r'(?im)^[ \t]*Foundation[ \t]*=[ \t]*(\w+)',body)
        if not m:
            continue
        value=m[1].lower()
        if value=='custom':
            coords=re.findall(r'(?im)^[ \t]*Foundation\.\d+\s*=\s*(-?\d+)\s*,\s*(-?\d+)',body)
            if not coords:
                continue
            cells=tuple((int(x),int(y)) for x,y in coords)
        elif value=='3x3refinery':
            cells=tuple(p for p in _rect(3,3) if p!=(2,1))
        elif re.fullmatch(r'\dx\d',value):
            cells=_rect(*map(int,value.split('x')))
        else:
            continue
        shapes[name.strip().upper()]=cells
    return shapes


@lru_cache(maxsize=4096)
def _image(code):
    t=code.upper()
    if t.endswith('B') and (t[:-1] in _VEHICLES or t[:-1] in _DOORS):
        return t[:-1]
    return mo_rules().get(t.lower(),{}).get('image',t).upper()


def _offsets(u):
    if u.get('kind',3)!=3 or not u.get('cell'):
        return ()
    t=_image(u.get('type') or '')
    return _TRACK if t in _VEHICLES else _DOORS.get(t,())


def gate(u):
    """Preferred infantry dock or the war factory's ClearBib head."""
    offsets=_offsets(u)
    if offsets:
        x,y=u['cell']
        dx,dy=offsets[0]
        return x+dx,y+dy


def _translate(cell,offsets):
    x,y=cell
    return {(x+dx,y+dy) for dx,dy in offsets}


def building_cells(u):
    """Occupied foundation including irregular Ares footprints and Image aliases."""
    if u.get('kind',3)!=3 or not u.get('cell'):
        return set()
    t=_image(u.get('type') or '')
    offsets=_foundations().get(t)
    if offsets is None:
        offsets=_rect(*_FALLBACK.get(t,(1,1)))
    return _translate(u['cell'],offsets)


def apron(u):
    offsets=_offsets(u)
    return _translate(u['cell'],offsets) if offsets else set()


def _zones(u):
    offsets=_offsets(u)
    if not offsets:
        return set(),set()
    core=offsets[:3] if offsets is _TRACK else offsets[:1]
    return _translate(u['cell'],core),_translate(u['cell'],offsets)


def site_clearance(s,product,cells):
    """Partition supplied legal sites into clear, tight turns and blocked exits."""
    new=dict(type=product,cell=(0,0))
    core,aprons=set(),set()
    fixed=set()
    production=_offsets(new)
    for u in s.get('objects',()):
        if u.get('kind')!=3 or not (u.get('hp') or u.get('constructing')):
            continue
        if u.get('side') in (0,1):
            first,other=_zones(u)
            core.update(first)
            aprons.update(other)
        if production:
            fixed.update(building_cells(u))
    if not production and not aprons:
        return cells,[],[]
    if production:
        # The survey is sparse. Only positive obstacle evidence counts.
        index=8 if production is _TRACK else 7
        for row in (s.get('survey') or {}).get('terrain',()):
            if len(row)>index and (row[6] or row[index]==0 and not row[5]):
                fixed.add(tuple(row[:2]))
    ranks=[[],[],[]]
    for c in cells:
        new['cell']=c
        footprint=building_cells(new)
        first,other=_zones(new)
        if footprint & core or first & fixed:
            ranks[2].append(c)
        elif footprint & aprons or other & fixed:
            ranks[1].append(c)
        else:
            ranks[0].append(c)
    return ranks


def clear_sites(s,product,cells):
    """A blocked apron is not an illegal build. Always allow the original fallback."""
    if len(cells)<2:
        return cells
    clear,tight,_=site_clearance(s,product,cells)
    return clear or tight or cells
