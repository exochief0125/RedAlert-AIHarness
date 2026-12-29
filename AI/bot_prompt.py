"""The archive retains the rich observation. Each wire message is self-contained."""
import json
import math
from player_tools import BASE_ROLE,TOOL_HELP
from bot_rules import LANE_NAMES
from economy import MINERS

SYSTEM=BASE_ROLE+"""
每轮结合经济和任务安排开支。结合在产余款、电力、威胁和其他收入决定是否暂缓消费。资金净变化含全部收支。保持前线指挥。
情报格式：己方按型号和类别分组，每行[ID,x,y,可选状态]。类别0步兵1车2空3建筑。无状态表示满血静止，状态含血量、移动、目的地、目标等。其他可见对象为[ID,型号,x,y,血量]，共享敌情没有ID。地形空值表示未知。历史位置仅供参考。已有目的地的部队可继续执行原令，避免重复调遣。"""

def role_for(packet):
    enabled=set(packet['当前操作'])
    if packet['可造及价格']:
        enabled.add('生产')
    if packet['工厂和可放位置']:
        enabled.add('工厂')
    if any(sw.get('ready') for sw in packet['超武']):
        enabled.add('超武')
    return SYSTEM+'\n'+''.join(help_text for k,help_text in TOOL_HELP.items() if k in enabled)

def encode(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':'))

def army(rows):
    by_type={}
    # Keep all exposed IDs. Omit default-valued columns, not damaged/engaged units.
    for uid,typ,x,y,hp,full,moving,target,deployed,ammo,cargo,dest,kind,rank,armed,mission in rows:
        name=f'{typ}/{kind}'
        line=[uid,x,y]
        info={}
        if hp!=full:
            info['血']=f'{hp}/{full}'
        if moving:
            info['移动']=dest or True
        elif dest:
            info['目的地']=dest
        if target:
            info['目标']=target
        if deployed:
            info['已部署']=1
        if ammo is not None and ammo>=0:
            info['弹药']=ammo
        if cargo:
            info['载员']=cargo
        if rank:
            info['等级']=rank
        if armed==0 and kind!=3:
            info['武器就绪']=0
        if mission not in (None,5,11):
            info['指令']=mission
        if info:
            line.append(info)
        by_type.setdefault(name,[]).append(line)
    return dict(sorted(by_type.items()))

def recent(rows):
    out=[]
    for item in rows:
        ack=item.get('ack') or {}
        orders=[]
        for a in item.get('orders',[]):
            row=[a['op']]
            if a.get('units'):
                row.append(a['units'])
            if a.get('product'):
                row.append(a['product'])
            if 'target' in a or 'cell' in a:
                row.append(a.get('target',a.get('cell')))
            orders.append(row)
        out.append({k:v for k,v in dict(意图=item.get('goal'),执行=orders,
            回执=ack.get('statuses') or ack.get('error'),失败=item.get('rejected') or item.get('errors'),
            位置到达数存活数=item.get('目标位置和到达数及存活数')).items() if v})
    return out

def parallel(p):
    options=p['当前操作']
    mobile=[u for u in p['我方'] if u[12]!=3]
    ids={u[0] for u in mobile}
    fb=p.get('并行反馈',{})
    active={LANE_NAMES.get(k,k) for k in p['工厂和可放位置']}
    active.update(p.get('分批待送',{}))
    active.update(p.get('混编与出击',{}).get('按缺口滚动补5',()))
    idle={}
    builders={a['ID'] for a in p.get('基地资产',{}).get('基地车',[])}
    for uid,typ,x,y,hp,full,moving,target,deployed,ammo,cargo,dest,*rest in mobile:
        if uid not in builders and typ not in MINERS and not (moving or target or dest or deployed):
            idle.setdefault(typ,[]).append(uid)
    tactics=dict(静止无目标ID=idle,有移动或目标数=sum(bool(u[6] or u[7] or u[11]) for u in mobile))
    miners=[u[0] for u in mobile if u[1] in MINERS]
    if miners:
        tactics['经济单位矿车ID']=miners
    production=dict(空闲可排产线=[k for k in options.get('可生产部队及价格',{}) if k not in active])
    base=dict(可开工线=list(options.get('可新建建筑及价格',{})),
              待放置=list(options.get('可放置建筑和位置',{})),可原地展开为建造厂的基地车ID=options.get('可展开单位ID',[]))
    slow=ids.intersection(fb.get('未明显接近移动目标',[]))
    if slow:
        tactics['未明显接近移动目标']=sorted(slow)
    if fb:
        fresh=fb['近600帧新增在场单位']
        sample=sorted(ids.intersection(fresh))
        if len(sample)<len(fresh):
            production['近600帧新增仍在场总数']=len(fresh)
            if sample:
                production['新增在场单位ID节选']=sample[:16]
        else:
            production['近600帧新增在场单位ID']=sample
        failures=fb['近600帧出厂失败次数']
        if failures:
            production['近600帧出厂失败次数']=failures
            if p.get('出兵与通行'):
                return dict(tactics=tactics,production=production,base=base)
            # The engine doesn't identify the blocked exit. Only show proximity.
            buildings=[u for u in p['我方'] if u[12]==3]
            nearby=[u for u in mobile if u[12] in (0,1)
                    and any(math.dist(u[2:4],b[2:4])<=4 for b in buildings)]
            production['建筑附近地面单位ID']=[u[0] for u in nearby]
            # These samples don't prove that a route from the factory exists.
            clear=[row[:2] for row in p['附近地形'] if len(row)>8 and row[6]==0
                   and row[7]==row[8]==1 and any(math.dist(row[:2],u[2:4])<=14 for u in nearby)
                   and all(math.dist(row[:2],b[2:4])>4 for b in buildings)]
            if clear:
                production['疏散参考格需判断路径']=clear[:3]
    return dict(tactics=tactics,production=production,base=base)

def compact(packet):
    p=packet
    # Stable mission, schema, tech and stationary assets before changing units and time.
    units=army(p['我方'])
    data=dict(任务=p['任务'],地形字段=p.get('地形字段'),
              **p['当前操作'],
              己方建筑={k:v for k,v in units.items() if k.endswith('/3')},
              编组=p['编组'],我方数量=p['我方数量'],盟军数量=p['盟军数量'])
    queues={k:{key:v for key,v in f.items() if key!='sites'} for k,f in p['工厂和可放位置'].items()}
    data.update(己方部队={k:v for k,v in units.items() if not k.endswith('/3')},
                资金=p['资金'],电力产耗=p['电力产耗'],当前生产队列=queues,
                超武=p['超武'],盟军=p['盟军ID型号坐标血量'],中立建筑=p['中立建筑'])
    if p.get('电脑盟友ID型号坐标血量'):
        data['电脑盟友可护卫']=p['电脑盟友ID型号坐标血量']
    bases=p['已发现敌基地']
    shared={(o['type'],*o['cell']) for o in bases if o['target'] is None}
    direct={o['target'] for o in bases if o['target'] is not None}
    # Prioritize the actual base reports and the enemies closest to friendly units.
    coords=[r[2:4] for r in p['我方']]
    def nearby(rows,offset,cap):
        def key(r):
            return min((math.dist(r[offset:offset+2],xy) for xy in coords),default=0)
        return sorted(rows,key=key)[:cap]
    foes=[r for r in p['可锁定敌方ID型号坐标血量'] if r[0] not in direct]
    reports=[r for r in p['共享敌情型号坐标血量'] if tuple(r[:3]) not in shared]
    data.update(敌方数量=p['敌方数量'],已发现敌基地=bases,
        可锁定敌军=nearby(foes,2,20),共享敌情=nearby(reports,1,10),
        失联目标最后位置=[[r['type'],*r['cell'],r['frame']] for r in p['最近已知失联目标']],
        未知边界参考坐标=p['未知边界参考坐标'],已探点数=p['已探点数'],待探索点数=p['待探索点数'],
        矿点=nearby(p['矿点'],0,6),附近地形=p['附近地形'][:5])
    events=[]
    for e in p['近期事件']+p['近期受击与损失']:
        if e['kind']=='commanded':
            continue # batch acknowledgements already appear in the history
        if e['kind'].endswith('_result'):
            row=[e['frame'],e['kind'],e.get('unit'),e.get('product'),e['value'],e.get('cell')]
        else:
            row=[e['frame'],e['kind'],e.get('unit',e.get('product')),e.get('other'),e.get('value')]
        if e['kind']=='refused':
            row.append(e.get('value2'))
        if row not in events:
            events.append(row)
    data.update(近期事件=events,近期行动=recent(p['上次行动与反馈']),
                时间剩余=p['时间剩余'],帧=p['帧'])
    for k in ('基地状态','紧急待办','基地建设','放置结果','自动放置','建造方位参考','建筑升级','暂缓建造','防御态势'):
        if k in p:
            data[k]=p[k]
    if '经济' in p:
        # Production options and prices are already in the catalog. Keep
        # historical reports intact without highlighting any mining purchases.
        hints={'可增建矿场及价格','可增购矿车及价格','可建矿场及价格','可补矿车及价格',
               '补最便宜矿车并付已知余款后预计结余','开局','采矿风险','矿车生产条件','可建战车工厂及价格'}
        data['经济']={k:v for k,v in p['经济'].items() if k not in hints}
    data['本轮分别决策']=parallel(p)
    if p.get('出兵与通行'):
        data['出兵与通行']=p['出兵与通行']
    if p.get('混编与出击'):
        data['混编与出击']=p['混编与出击']
    if p.get('据点与驻军'):
        data['据点与驻军']=p['据点与驻军']
    from capabilities import capability_brief
    if tips:=capability_brief(p):
        data['本局能力']=tips
    return encode({k:v for k,v in data.items() if v is not None and v!=[] and v!={}})
