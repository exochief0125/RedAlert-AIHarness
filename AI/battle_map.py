"""Seat-local map projection and names. Nothing here reads scenario objects or issues orders."""
import math
import re
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass

from mission_intel import YARDS,is_mcv

# MO336 Capturable + NeedsEngineer buildings. Never infer a site from the map file.
TECH=set('CAAIRP CASTRF CASHLD CATPAD CAACAD CADEFB CAHMCH CAAERO CADOCK CAMISL CAREFN CACOMN '
         'CAEXPS CAHMG CACANN CASSAM CATUR CAART CASAM CABANK CAPOWR CANRCT CAMACH CATHOSP '
         'CAFHOSP CASLAB CAPOWR2'.split())
REGIONS=('A1左上','A2上','A3右上','B1左','B2中','B3右','C1左下','C2下','C3右下')

@dataclass(frozen=True)
class Grid:
    width:int
    left:int
    top:int
    w:int
    h:int

    @classmethod
    def read(cls,path):
        # Only [Map] Size and LocalSize. Other sections (including MapPack) can
        # have another Size. Mirror playfield.rs::from_raw_local_size.
        try:
            active=False
            fields={}
            with path.open(encoding='utf-8-sig',errors='replace') as f:
                for line in f:
                    line=line.split(';',1)[0].strip()
                    if line.startswith('['):
                        active=line.lower()=='[map]'
                    elif active:
                        k,_,v=line.partition('=')
                        k=k.strip().lower()
                        if k in ('size','localsize'):
                            fields[k]=tuple(map(int,v.split(',')))
                            if len(fields)==2:
                                break
            _,_,width,height=fields['size']
            x,y,w,h=fields['localsize']
            left,top=max(2,x),max(2,y)
            w=min(w+min(0,x),width-left-2)
            h=min(h+min(0,y),height-top-6)
            if min(w,h)>0 and width+height<=512:
                return cls(width,left,top,w,h)
        except (OSError,ValueError,KeyError):
            pass
        return None

    def percent(self,cell):
        # Map-plane position, independent of the camera, height and zoom.
        x,y=cell
        def pct(n,span):
            value=round(max(0,min(100,n*50/span)),1)
            return int(value) if value==int(value) else value
        return [pct(x-y+self.width-2*self.left,self.w),
                pct(x+y-self.width-2*self.top,self.h)]

    def raw(self,p):
        if not isinstance(p,list) or len(p)!=2 or not all(type(i) in (int,float) and 0<=i<=100 for i in p):
            raise ValueError('地图坐标需为0到100的[x,y]')
        # At half-cell ties independent rounding can cross a strict map edge.
        # Select the closest lattice point that passes VERA's planar inequalities.
        u=self.left+p[0]*self.w/100
        v=self.top+p[1]*self.h/100
        x,y=u+v,self.width+v-u
        a,b=round(x),round(y)
        def inside(i,j):
            return (2*self.left<i-j+self.width<2*(self.left+self.w)
                    and 2*self.top<i+j-self.width<=2*(self.top+self.h)+2)
        if inside(a,b):
            return [a,b]
        return min(([i,j] for i in range(a-1,a+2) for j in range(b-1,b+2) if inside(i,j)),
                   key=lambda pos:math.dist(pos,(x,y)))

def region(p):
    return REGIONS[min(2,int(p[1]*3/100))*3+min(2,int(p[0]*3/100))]

def owner(u):
    return ('我方','电脑盟友' if u.get('computer_ally') else '玩家','敌方','中立')[u['side']]

def category(u):
    if u.get('kind')==3 and (u.get('yard') or u['type'] in YARDS):
        return {0:'BASE',1:'ALLY' if u.get('computer_ally') else 'PLAYER',2:'ENEMY',3:'SITE'}[u['side']]
    if u['type']=='CAOILD':
        return 'OIL'
    if u['type'] in TECH:
        return 'TECH'
    if u['side']==0 and is_mcv(u):
        return 'MCV'
    return None

class Atlas:
    """One per match epoch. IDs are issued once, independent of display order."""
    def __init__(self,grid):
        self.grid=grid
        self.ids={}
        self.counts=Counter()
        self.mines={}
        self.ore={}
        self.last_scan=None

    def name(self,prefix,key):
        if (prefix,key) not in self.ids:
            self.counts[prefix]+=1
            self.ids[prefix,key]=prefix+str(self.counts[prefix])
        return self.ids[prefix,key]

    def scan(self,survey):
        stamp=survey.get('frame')
        if stamp is not None and self.last_scan==stamp:
            return
        self.last_scan=stamp
        stride=survey.get('stride',8)
        for row in survey.get('terrain',[]):
            if len(row)<5 or row[4] is None:
                continue
            point=tuple(row[:2])
            if row[4]>0:
                self.ore[point]=row[4]
            else:
                self.ore.pop(point,None)
        # Eight-neighbour components on the sampled lattice. Preserve the
        # largest overlap after depletion, splitting or additional exploration.
        remaining=set(self.ore)
        patches=[]
        for start in sorted(self.ore):
            if start not in remaining:
                continue
            remaining.remove(start)
            patch={start}
            todo=[start]
            while todo:
                x,y=todo.pop()
                for a in (-stride,0,stride):
                    for b in (-stride,0,stride):
                        p=x+a,y+b
                        if p in remaining:
                            patch.add(p)
                            todo.append(p)
                            remaining.remove(p)
            patches.append(patch)
        pairs=sorted((-len(points & patch),name,i) for name,points in self.mines.items()
                     for i,patch in enumerate(patches) if points & patch)
        matched={}
        for _,name,i in pairs:
            if i not in matched and name not in matched.values():
                matched[i]=name
        self.mines={}
        for i,patch in enumerate(patches):
            if i not in matched:
                self.counts['MINE']+=1
                matched[i]='MINE'+str(self.counts['MINE'])
            self.mines[matched[i]]=patch

    def snapshot(self,s):
        if not self.grid:
            return None
        self.scan(s.get('survey') or {})
        sites={}
        for u in s['objects']:
            if u.get('side') not in (0,1,2,3) or (u.get('hp') or 0)<=0:
                continue
            prefix=category(u)
            if not prefix:
                continue
            key=u['id']
            name=self.name(prefix,key)
            site=dict(cell=list(u['cell']),kind=prefix,type=u['type'],owner=owner(u),hp=u['hp'])
            if u.get('shared'):
                site['shared']=True
            else:
                site['id']=key
            if prefix=='MCV' and u.get('destination'):
                site['destination']=list(u['destination'])
            sites[name]=site
        for name,points in self.mines.items():
            center=[round(sum(p[k] for p in points)/len(points)) for k in (0,1)]
            # Pick a real sample for harvest. A centroid may lie in a river.
            sample=min(points,key=lambda p:(math.dist(p,center),p))
            sites[name]=dict(kind='MINE',cell=center,sample=list(sample),
                             amount=sum(self.ore[p] for p in points))
        return dict(bounds=vars(self.grid).copy(),sites=sites)

def summary(index):
    grid=Grid(**index['bounds'])
    out={}
    labels={'BASE':'我方基地','PLAYER':'玩家基地','ALLY':'友军基地','ENEMY':'敌基地',
            'MCV':'我方基地车','SITE':'中立建造厂'}
    order=('BASE','PLAYER','MCV','MINE','OIL','ENEMY','ALLY','TECH','SITE')
    for name,t in sorted(index['sites'].items(),key=lambda kv:(order.index(kv[1]['kind']),kv[0])):
        p=grid.percent(t['cell'])
        k=t['kind']
        if k=='MINE':
            desc='矿区 采样量'+str(t['amount'])
        elif k in ('OIL','TECH'):
            desc=t['owner']+('油井' if k=='OIL' else t['type'])
            if t['owner'] in ('敌方','中立') and not t.get('shared'):
                desc+=' 可尝试占领'
        else:
            desc=labels[k]
        if k=='MCV':
            desc+=' ID'+str(t['id'])
            if t.get('destination'):
                dest=grid.percent(t['destination'])
                desc+=' 前往'+region(dest)+str(dest)
        if t.get('shared'):
            desc+=' 共享仅定位'
        out[name]=[region(p),*p,desc]
    return dict(全图坐标='0~100 右X+ 下Y+',地标=out)


def corner_index(board,text):
    # A lookup only, never an order. Do not reinterpret "基地左下方" as global.
    areas=set()
    for match in re.finditer(r'(?:地图|全图|小地图|^|去|到|往|在|[，。\s])(左上|右上|左下|右下)角',text):
        areas.add(match[1])
    return {r:[name for name,row in board['地标'].items() if row[0]==r]
            for r in REGIONS if r[2:] in areas}

def project_options(opts,grid):
    for k,sites in opts.get('可放置建筑和位置',{}).items():
        opts['可放置建筑和位置'][k]=[grid.percent(c) for c in sites]
    for row in opts.get('展开需另选位置',{}).values():
        row['当前位置']=grid.percent(row['当前位置'])
        row['移动参考位置']=[grid.percent(c) for c in row['移动参考位置']]

def project(wire,index):
    """Project the prompt only. Raw snapshots, engine orders and memory stay in cells."""
    g=Grid(**index['bounds'])
    xy=g.percent
    wire=deepcopy(wire)
    live=wire['即时']
    for key in ('己方建筑','己方部队'):
        for units in live.get(key,{}).values():
            for row in units:
                row[1:3]=xy(row[1:3])
                if len(row)>3:
                    for field in ('移动','目的地'):
                        if isinstance(row[3].get(field),list):
                            row[3][field]=xy(row[3][field])
    for key,off in (('真人队友可护卫',2),('电脑盟友可护卫',2),('中立建筑',2),('可锁定敌军',2),
                    ('共享敌情',1),('未知边界参考坐标',0),('附近地形',0),('矿点',0)):
        for row in live.get(key,[]):
            row[off:off+2]=xy(row[off:off+2])
    for row in live.get('已发现敌基地',[]):
        row['cell']=xy(row['cell'])
    for row in live.get('放置结果',[]):
        if row[2]:
            row[2]=xy(row[2])
    ref=live.get('建造方位参考',{})
    for k,row in ref.items():
        if k=='中心':
            ref[k]=xy(row)
        else:
            row[2]=xy(row[2])
    prod=live['本轮分别决策']['production']
    if '疏散参考格需判断路径' in prod:
        prod['疏散参考格需判断路径']=[xy(c) for c in prod['疏散参考格需判断路径']]
    project_options(live['本轮可选项'],g)
    for row in wire.get('实时任务情报',{}).get('基地资产',{}).get('基地车',[]):
        for k in ('位置','目的地'):
            if row.get(k):
                row[k]=xy(row[k])
        if '空地参考坐标' in row:
            row['空地参考坐标']=[xy(c) for c in row['空地参考坐标']]
    for row in wire['战场']['失联目标最后位置']:
        row[1:3]=xy(row[1:3])
    for row in wire['战场'].get('己方遇袭末帧区域中心受损对象数',[]):
        row[1]=xy(row[1])
    for row in wire['短期'].get('事件',[]):
        if len(row)>5 and row[1].endswith('_result') and row[5]:
            row[5]=xy(row[5])
    return dict(地图=summary(index),**wire)

# Destination verbs use cells. Object verbs require a fresh visible identity.
POINT={'move','attack_move','scout','retreat','defend','guard','rally','harvest','force_attack','superweapon'}
OBJECT={'attack','capture','move_to_object','escort','plant_c4','enter'}

def approach(site,vehicle,s,grid):
    """Approach a deposit. Only the engine can confirm the deployment footprint."""
    center=site['cell']
    cap=vehicle.get('deployment') or {}
    if math.dist(vehicle['cell'],center)<=10:
        if cap.get('allowed') and cap.get('site_ok'):
            return vehicle['cell']
        nearby=[p for p in cap.get('sites',[]) if math.dist(p,center)<=10]
        if nearby:
            return min(nearby,key=lambda p:math.dist(p,center))
    # Prefer a surveyed clear track cell near ore, never an unexplored offset.
    survey=s.get('survey') or {}
    cells=[r for r in survey.get('terrain',[]) if len(r)>=9 and r[6]==0 and r[8]==1
           and math.dist(r[:2],center)<=10 and region(grid.percent(r[:2]))==region(grid.percent(center))]
    if cells:
        return min(cells,key=lambda r:(r[4]!=0,math.dist(r[:2],center),r[:2]))[:2]
    # Sparse or older frames can lack terrain flags. Never deliberately send
    # the MCV to a sample known to be blocked or impassable.
    if any(len(r)>=9 and r[:2]==site['sample'] and (r[6]==1 or r[8]==0)
           for r in survey.get('terrain',[])):
        raise ValueError('矿区落点受阻，先侦察附近空地')
    return site['sample']

def translate(actions,old,s,groups):
    """Lower model-only arguments before the normal seat, placement and order checks."""
    index=old.get('_map')
    if not index and not any(isinstance(a,dict) and 'landmark' in a for a in actions):
        return actions,{}
    grid=Grid(**index['bounds']) if index else None
    now={u['id']:u for u in s['objects'] if (u.get('hp') or 0)>0}
    translated=[]
    errors={}
    for i,a in enumerate(actions):
        try:
            if not isinstance(a,dict) or not isinstance(a.get('op'),str):
                translated.append(a)
                continue
            a=dict(a)
            if 'landmark' in a:
                if not grid:
                    raise ValueError('本局没有地图索引')
                if any(k in a for k in ('cell','target','path')):
                    raise ValueError('landmark与cell、target、path只能选一种')
                key=a.pop('landmark')
                if not isinstance(key,str):
                    raise ValueError('地标需使用名称')
                key=key.strip().upper()
                t=index['sites'].get(key)
                zone=next((j for j,r in enumerate(REGIONS) if key in (r[:2],r)),None)
                op=a['op']
                if key in index.get('frontiers',{}):
                    if op not in ('scout','move'):
                        raise ValueError('侦察边缘只允许scout或move')
                    t=dict(kind='FRONT',cell=index['frontiers'][key])
                if not t and zone is None:
                    raise ValueError('本轮没有该地标')
                if op in POINT:
                    if op=='harvest' and (not t or t['kind']!='MINE'):
                        raise ValueError('采矿需要矿区地标')
                    if t:
                        dest=t['cell']
                        if t['kind']=='MINE':
                            ids=a.get('units',groups.get(str(a.get('group')),[]))
                            if op=='harvest':
                                dest=t['sample']
                            elif op=='move' and isinstance(ids,list):
                                vehicle=next((now[u] for u in ids if type(u)==int and u in now
                                              and now[u]['side']==0 and is_mcv(now[u])),None)
                                dest=approach(t,vehicle,s,grid) if vehicle else t['sample']
                        elif t['kind']=='MCV':
                            vehicle=now.get(t['id'])
                            if not vehicle or vehicle['side']!=0 or not is_mcv(vehicle):
                                raise ValueError('基地车已失效')
                            dest=vehicle['cell']
                    else:
                        dest=grid.raw([(zone%3+.5)*100/3,(zone//3+.5)*100/3])
                    a['cell']=dest
                elif op in OBJECT:
                    if not t or 'id' not in t:
                        raise ValueError('区域、矿区或共享情报不能当作对象锁定')
                    obj=now.get(t['id'])
                    if (not obj or obj.get('shared') or obj['type']!=t['type'] or owner(obj)!=t['owner']
                            or (t['kind']!='MCV' and obj['cell']!=t['cell'])):
                        raise ValueError('地标已失联或归属变化，按最新情报重选')
                    if op=='capture' and (t['kind'] not in ('OIL','TECH','ENEMY','SITE') or obj['side'] not in (2,3)):
                        raise ValueError('只能占领非友方建筑')
                    a['target']=t['id']
                else:
                    raise ValueError('该操作不接受地标')
            elif grid:
                if 'cell' in a:
                    a['cell']=grid.raw(a['cell'])
                if 'path' in a:
                    if not isinstance(a['path'],list) or len(a['path'])>16:
                        raise ValueError('路径坐标无效')
                    a['path']=[grid.raw(p) for p in a['path']]
            translated.append(a)
        except ValueError as error:
            # Retain indices so another channel can still execute independently.
            errors[i]=str(error)
            translated.append({})
    return translated,errors
