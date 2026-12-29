"""Local seat tools: only proposals from the model may generate orders."""
import json
import math
from collections import Counter
from agent import OPS, by_side
from commander import center
from economy import Economy
from mission_intel import base_assets,is_mcv,YARDS
from bot_rules import Options, STRUCTURES, factory_snapshot
from placement import reference
from defense_layout import defense_summary, home_sites
from capabilities import commandable_powers, manual_power_issue

ACTION_POLICY = "tactics、production、base三个数组都要保留，每个都可以是[]，也可以同时为[]。无需新命令时，三个数组都填[]，goal简述原因。空数组表示该项不下新命令，已有行动和生产继续，无需凑单。"

BASE_ROLE = """你在心灵终结实时游戏扮演独立的二号玩家，与真人合作。读任务和实时情报，自行选兵、坐标、目标、时机，完成任务优先。禁止操作盟友。有部队时主动派少量快速单位侦察未知边界，发现军事目标后选择集火、绕行、支援或推进，留守防御。不要攻击平民。生产、造建筑服务于任务，勿只造兵不出击。受阻改路，不对正在执行的行动反复下令。已知旧位置不代表仍有敌人。共享敌人只能向其坐标attack_move。若简报要求消灭敌方且已发现敌基地，必须利用其坐标组织有针对性的进攻，不要继续盲探或返回旧侦察点。NAWEAP是战车工厂，NACNST是建造厂，优先集火可锁定威胁。增援从可生产部队及价格中选，基地发展从可新建建筑及价格中选。每轮仅选用本次列出的工具与对象。GACNST是己方盟军建造厂，GAPILE是兵营，E1是步兵。
每轮并行管理三个方面。只输出一个JSON对象 {"tactics":[],"production":[],"base":[],"goal":"简短说明本轮取舍"}，元素是独立命令对象。""" + ACTION_POLICY + """
tactics指挥部队，如{"op":"scout","units":[整数ID],"cell":[x,y]}，可分队同时行动。production用{"op":"queue","product":"可生产的部队代号","count":数量}补兵。base管理展开、建筑排产、放置与防御。三者同帧执行，不必等待另一项完成。分别看前线需求、兵力补充和基地发展，有需要且条件具备时一起下令。每条生产线独立考虑。生产回执Ok只是受理，出厂失败时检查出口，调离附近堵路单位或改集结点，规划建筑要留出通道。
同一单位在一轮中只能接一条普通命令。绝不编造编号，units必须取自我方，target为一个整数ID。工具表如下，参数按列填写。"""
COMMON_TOOLS="""units+cell: move移动,attack_move沿途攻击,scout侦察,retreat撤退,defend驻防,rally设工厂集结点,force_attack强攻地面,harvest采矿
units+target: move_to_object接近,attack集火,escort护卫友军,capture占领,plant_c4爆破,enter进入
units: stop停止,sell卖建筑,repair维修,unload卸客,scatter散开,set_primary主工厂
guard警戒用units及可选cell或target。sell_wall卖墙用cell，take_product领取用factory(2步兵3车辆4海军5飞机，默认自动领取)。
plan_waypoint用units+waypoint(0移动1接近3攻击4攻移5守卫17占领18爆破21强攻25进入26采矿)+相应cell或target，plan_connect用units及cell或target，plan_commit无参数提交。patrol循环巡逻用units+path坐标数组。group编组用name+units，以后可用group字段代替units。"""

BASE_ROLE+='\n'+COMMON_TOOLS

TOOL_HELP={
    '可展开单位ID':'deploy展开基地车，units只能填当前可原地展开为建造厂的基地车ID。',
    '非基地车变形ID按型号':'非基地车变形也用deploy，只能改变作战形态或转为其他设施，不会建立基地。',
    '可切换部署ID':'toggle_deploy用units切换步兵的作战姿态。',
    '可收起建筑ID':'undeploy用units收起已列出的可移动设施，建造厂只在明确迁移基地时收起。',
    '展开需另选位置':'可用move将车辆移到参考位置，停稳后再判断。',
    '生产':'queue用product选当轮可生产部队或可新建建筑。部队按型号列出count，建筑单件。',
    '工厂':'pause暂停/cancel取消用product，take_product领取用factory(2步兵3车辆4海军5飞机，默认自动领取)。',
    '可放置建筑和位置':'place放置未托管的完工建筑用product+direction，自动选格和重试。新建一律用queue+product+direction。',
    '超武':'superweapon发射用product+cell，仅限超武表中ready为1的可手动项。',
}
ROLE=BASE_ROLE+'\n'+''.join(TOOL_HELP.values())

def situation(mission,s,memory,groups,history,events,economy=None):
    own,ally,foes=(by_side(s,i) for i in range(3))
    opts=Options(s)
    yard=next((o['cell'] for o in own if o['kind']==3 and (o.get('yard') or o['type'] in YARDS)),None)
    origin=yard or (center(own) if own else [0,0])
    survey=s.get('survey') or {}
    rows=survey.get('terrain',[])
    near=lambda a: math.dist(a,origin)
    foes.sort(key=lambda o:(o['type'] not in YARDS,o['type'] not in ('NAWEAP','GAWEAP','YAWEAP','FAWEAP'),near(o['cell'])))
    def brief(t):
        return [t['id'],t['type'],*t['cell'],t['hp']]
    def friendly(t):
        return brief(t)+[t['max'],t['moving'],t['target'],t['deployed'],t.get('Ammo'),t.get('PassengerCount'),t.get('destination'),t['kind'],t.get('Rank'),t.get('WeaponReady'),t.get('mission')]
    def counts(items):
        return dict(Counter(u['type'] for u in items))
    front=memory.frontiers(s,origin)
    known=survey.get('explored',[])
    if not front and known:
        front=sorted(survey.get('unknown',[]),key=near)[:3]
    assets=YARDS | {'NAWEAP','GAWEAP','YAWEAP','FAWEAP','NARADR','NAREFN','NAHAND','GAREFN','GAPILE'}
    bases=[dict(type=o['type'],cell=o['cell'],hp=o['hp'],target=None if o.get('shared') else o['id'])
           for o in foes if o['type'] in assets]
    recent=[]
    for h in list(history)[-3:]:
        reached=[]
        for a in h.get('orders',[]):
            if 'cell' in a and a.get('units'):
                team=[u for u in own if u['id'] in a['units']]
                reached.append([a['cell'],sum(math.dist(u['cell'],a['cell'])<=5 for u in team),len(team)])
        recent.append(dict(h,目标位置和到达数及存活数=reached))
    # Keep commandable construction vehicles even in a 120+ unit fight.
    featured=set((s.get('traffic') or {}).get('建筑占主出口的厂ID',()))
    for row in (s.get('traffic') or {}).get('主要堵点',()):
        featured.update(row.get('样本ID',()))
        if row.get('厂'):
            featured.add(row['厂'][1])
    own.sort(key=lambda u:(not is_mcv(u),u['id'] not in featured))
    allies=sorted(ally,key=lambda o:near(o['cell']))
    human=[brief(t) for t in allies if not t.get('computer_ally')]
    computers=[brief(t) for t in allies if t.get('computer_ally')]
    # Keep human contacts visible even when a large native AI army is closer.
    human=human[:12-min(4,len(computers))]
    powers=s.get('superweapons',[])
    packet=dict(任务=mission['briefing'],帧=s['frame'],时间剩余=s.get('timer'),
        资金=s['money'],电力产耗=s['power'],可造及价格=opts.price,当前操作=opts.prompt(),
        工厂和可放位置=factory_snapshot(s),超武=commandable_powers(powers),我方数量=counts(own),
        我方字段='ID,型号,x,y,血,满血,移动中,目标,已部署,弹药,载员,目的地,类别(0兵1车2空3建筑),等级,武器就绪,当前指令',
        我方=[friendly(t) for t in own[:120]],编组=groups,盟军数量=counts(ally),
        盟军ID型号坐标血量=human,电脑盟友ID型号坐标血量=computers[:12-len(human)],
        已发现敌基地=bases[:8],敌方数量=counts(foes),可锁定敌方ID型号坐标血量=[brief(t) for t in foes if not t.get('shared')][:32],
        共享敌情型号坐标血量=[brief(t)[1:] for t in foes if t.get('shared')][:18],
        中立建筑=[brief(t) for t in by_side(s,3) if t['kind']==3][:8],
        最近已知失联目标=memory.lost_sites(s['frame']),未知边界参考坐标=front,
        已探点数=len(known),待探索点数=len(survey.get('unknown',[])),
        矿点=[[r[0],r[1],r[4]] for r in rows if r[4] and r[4]>0][:10],
        地形字段=survey.get('fields'),附近地形=sorted(rows,key=lambda r:near(r[:2]))[:8],
        近期事件=list(events)[-6:],近期受击与损失=[e for e in events if e['kind'] in ('damage','killed','refused') and s['frame']-e['frame']<600][-4:],上次行动与反馈=recent)
    if opts.buildings or opts.place:
        packet['建造方位参考']=reference(s,foes,(r for r in rows if r[4] and r[4]>0))
    for power in powers:
        if reason:=manual_power_issue(power.get('type')):
            packet.setdefault('受限支援',{}).setdefault(reason,[]).append(power['type'])
    if '受限支援' in packet:
        packet['近期事件']=[e for e in packet['近期事件'] if not (
            e.get('kind')=='super_ready' and manual_power_issue(e.get('product')))]
    packet['基地资产']=base_assets(s,own,opts)
    packet['经济']=(economy or Economy()).summary(s,own,opts)
    if s.get('placement_results'):
        packet['放置结果']=s['placement_results']
    if 'parallel_feedback' in s:
        packet['并行反馈']=s['parallel_feedback']
    if s.get('traffic'):
        packet['出兵与通行']=s['traffic']
    if s.get('forces'):
        packet['混编与出击']=s['forces']
    if s.get('support'):
        packet['据点与驻军']=s['support']
    if packet['基地资产']['可用建造厂数']:
        packet['基地状态']='建造厂已在场，基地已展开。'
    if summary:=defense_summary(s):
        packet['防御态势']=summary
    if opts.slots.summary:
        packet['建筑升级']=opts.slots.summary
    if opts.holds:
        packet['暂缓建造']=opts.holds
    auto=s.get('auto_place',{})
    manual={t:cells for t,cells in opts.place.items() if t not in auto}
    if auto:
        packet['自动放置']=auto
        if manual:
            packet['当前操作']['可放置建筑和位置']=manual
        else:
            packet['当前操作'].pop('可放置建筑和位置',None)
    if manual:
        packet['紧急待办']=[f'{t} 已完工，用place指定方向。' if home_sites(s,t,cells)
                         else f'{t} 仅剩远离本方基地的落点；无明确远端支援需要时用cancel释放防御线。'
                         for t,cells in manual.items()]
    for line in STRUCTURES:
        f=s['factories'].get(line,{})
        t=f.get('type')
        if not t or not f.get('ready') or t in opts.place or t in s.get('reserved_buildings',()):
            continue
        if f.get('placement')=='upgrade' and not f.get('sites'):
            if t in s.get('upgrade_wait',{}):
                elapsed,why=s['upgrade_wait'][t]
                reason=f"{why}，已阻塞{elapsed}帧，系统将自动取消以释放产线，释放前不能同线开工"
            else:
                reason=f"没有可安装的己方{f['host_type']}，检查宿主是否在建，必要时cancel取消升级释放产线"
        elif t in auto:
            reason='正在自动等候新位置，可移开挡路单位，无需再下放置指令'
        elif s.get('blocked_sites',{}).get(t):
            reason='刚才放置失败，暂避失效位置，等待新位置或cancel'
        else:
            reason='暂无可用位置，可移开挡路单位或cancel释放产线'
        packet.setdefault('紧急待办',[]).append(f'{t} 已完工，{reason}。')
    if opts.relocate:
        packet['基地建设']='车辆目前无法原地展开，可从参考位置中自行选择目的地。'
    return json.dumps(packet,ensure_ascii=False,separators=(',',':'))

CHANNELS=('tactics','production','base')

def parse_plan(text):
    value=json.loads(text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())
    require(isinstance(value,dict),'expected object')
    fields=CHANNELS if any(k in value for k in CHANNELS) else ('actions',)
    valid={k:value[k] for k in fields if isinstance(value.get(k),list)}
    require(valid,'expected action arrays')
    # No generated defaults. Keep a valid branch even if another is malformed.
    actions=[a for group in valid.values() for a in group]
    require(len(actions)<=32,'超过引擎批次容量')
    counts={k:len(v) for k,v in valid.items()}
    warnings=[[k,'指令栏缺失或格式错误'] for k in fields if k not in valid]
    return str(value.get('goal',''))[:100],actions,counts,warnings

def decode(text):
    return parse_plan(text)[:2]

HOUSE={'queue','pause','cancel','place','sell_wall','superweapon','take_product','plan_commit'}
CELLS={'move','attack_move','rally','force_attack','harvest','place','superweapon','sell_wall'}
OBJECTS={'move_to_object','attack','capture','plant_c4','enter'}
WAYPOINT={0:'move',1:'move_to_object',3:'attack',4:'attack_move',5:'guard',17:'capture',
          18:'plant_c4',21:'force_attack',25:'enter',26:'harvest'}
MACROS={'scout':'move','retreat':'move','defend':'guard','escort':'guard','patrol':'attack_move'}

def require(ok,why):
    if not ok:
        raise ValueError(why)

def coord(x):
    require(isinstance(x,list) and len(x)==2 and all(type(i)==int and 0<=i<512 for i in x),'坐标无效')
    return x

def ready(s):
    b=s.get('bot',{})
    return (s.get('seat')=='ally' and b.get('active') and b.get('slot')==2
            and b.get('domains')==15 and b.get('human_house')!=s['house']
            and not s.get('locked') and not s.get('defeated'))

class Player:
    def __init__(self):
        self.groups={}
        self.routes={}

    def compile(self,old,s,actions,*,squads=False):
        require(ready(s) and old['session']==s['session'] and 0<=s['frame']-old['frame']<900,'席位不可用或情报已过期')
        was={o['id']:o for o in old['objects']}
        now={o['id']:o for o in s['objects'] if (o.get('hp') or 0)>0}
        def live(i):
            return (type(i)==int and i in was and i in now and
                    all(was[i][k]==now[i][k] for k in ('side','type')))
        out,errors,scouts=[],[],[]
        used=set()
        offered=Options(old)
        current=Options(s)
        lanes=set()
        squad_lines=set()
        reserved=set()
        extras=[]
        for idx,a in enumerate(actions):
            try:
                require(isinstance(a,dict) and isinstance(a.get('op'),str),'需要op')
                line=None
                targets=[]
                verb=a['op']
                op=MACROS.get(verb,verb)
                require(op in OPS or op=='group','未知工具')
                units=a.get('units',self.groups.get(str(a.get('group')),[]))
                # Never mask an invented or allied ID. For a valid combat selection
                # that took losses during inference, let the survivors finish the task.
                if (op in ('move','attack_move','attack','guard','stop','scatter','move_to_object')
                    and isinstance(units,list) and 0<len(units)<=64 and all(
                        type(i)==int and i in was and was[i]['side']==0 for i in units)):
                    units=[i for i in units if live(i)]
                    require(units,'原队伍已失效')
                require(isinstance(units,list) and len(units)<=64 and bool(units)==(op not in HOUSE)
                        and all(live(i) and now[i]['side']==0 for i in units)
                        and len(units)==len(set(units)),'需要当前我方单位ID')
                if op=='group':
                    name=a.get('name')
                    require(isinstance(name,str) and 0<len(name)<=24 and (name in self.groups or len(self.groups)<32),'编组名无效')
                    self.groups[name]=units
                    continue
                if op in ('deploy','undeploy','toggle_deploy'):
                    require(all(was[i].get('deployed')==now[i].get('deployed') for i in units),'部署状态变化')
                if op=='deploy':
                    require(all(i in offered.deploy and i in current.deploy and
                            offered.deploy[i]==current.deploy[i] for i in units),'当前不可展开，请查看展开位置')
                    targets=[current.deploy[i] for i in units if current.deploy[i]]
                    require(len(set(targets))==len(targets) and not reserved.intersection(targets),'本轮该目标已有指令')
                if op=='toggle_deploy':
                    require(set(units)<=current.toggle & offered.toggle,'当前不可切换部署')
                if op=='undeploy':
                    require(set(units)<=current.pack & offered.pack,'当前不可收起')
                req={'op':op,'units':units}
                task=op
                if op=='plan_waypoint':
                    k=a.get('waypoint')
                    require(type(k)==int and k in WAYPOINT,'路径命令无效')
                    task=WAYPOINT[k]
                    req['waypoint']=k
                if verb=='patrol':
                    path=a.get('path')
                    require(isinstance(path,list) and 2<=len(path)<=16 and all(coord(c) for c in path),'巡逻需要2到16个坐标')
                    a=dict(a,cell=path[0])
                if verb=='escort':
                    require(live(a.get('target')) and now[a['target']]['side'] in (0,1),'护卫需要友方目标')
                if verb=='defend':
                    coord(a.get('cell'))
                if task in ('guard','plan_connect'):
                    if 'target' in a:
                        task='move_to_object'
                    elif 'cell' in a or task=='plan_connect' or op=='plan_waypoint':
                        task='move'
                if task in CELLS:
                    req['cell']=coord(a.get('cell'))
                    require('target' not in a,'坐标与目标冲突')
                if task in OBJECTS:
                    target=a.get('target')
                    require(live(target) and not now[target].get('shared') and not was[target].get('shared'),'目标不可锁定')
                    require(task not in ('attack','plant_c4') or now[target]['side']==2,'只能攻击敌军')
                    require('cell' not in a,'坐标与目标冲突')
                    req['target']=target
                count=1
                if op in ('queue','pause','cancel','place','superweapon'):
                    product=a.get('product')
                    require(isinstance(product,str) and 0<len(product)<=80,'需要产品代号')
                    req['product']=product
                    if op=='queue':
                        count=a.get('count',1)
                        require(type(count)==int and 1<=count<=32,'每批最多32条')
                        if product in current.holds:
                            raise ValueError(product+' 暂缓建造：'+current.holds[product])
                        busy=current.factories.get(current.lanes.get(product),{})
                        if busy.get('placement')=='upgrade' and busy.get('ready') and not busy.get('sites'):
                            raise ValueError(f"{product} 无法开工，{busy['type']}占用同一产线")
                        require(product in current.available and product in offered.available,'当前生产选项已变化')
                        line=current.lanes[product]
                        require(line==offered.lanes[product],'生产线变化')
                        if line in STRUCTURES:
                            require(count==1,'建筑只接受单件指令')
                            targets=[product]
                        elif squads:
                            targets=[product]
                    if op in ('pause','cancel','place'):
                        line=current.active.get(product)
                        require(line and line==offered.active.get(product),'队列已变化')
                    if op=='place':
                        # A sample can rotate while the model thinks. The engine
                        # validates the exact footprint again at dispatch.
                        offered_cell=req['cell'] in offered.place.get(product,[])
                        sampled=s['factories'][line].get('placement') in ('building','wall')
                        fresh=product in current.place and (sampled or req['cell'] in current.place[product])
                        require(offered_cell and fresh and req['cell'] not in
                                s.get('blocked_sites',{}).get(product,[]),'建筑或位置不可用')
                        targets=[product]
                    if op=='superweapon':
                        if reason:=manual_power_issue(product):
                            raise ValueError(reason)
                        require(any(f['type']==product and f['ready'] for f in s.get('superweapons',[])),'超武未就绪')
                if op=='take_product':
                    require(type(a.get('factory'))==int and a['factory'] in range(2,6),'工厂无效')
                    req['factory']=a['factory']
                if op=='take_product':
                    line={2:'Infantry',3:'Vehicle',4:'Naval',5:'Aircraft'}[req['factory']]
                require(not reserved.intersection(targets),'本轮该目标已有指令')
                # Only the bot spooler can sequence several types on one unit line.
                member=squads and op=='queue' and line not in STRUCTURES
                require(line is None or line not in lanes or (member and line in squad_lines),
                        '本轮该生产线已收到指令')
                require(len(out)<32,'批次已满')
                if not op.startswith('plan_'):
                    require(not used.intersection(units),'同一单位指令冲突')
                    used.update(units)
                if line is not None:
                    lanes.add(line)
                    if member:
                        squad_lines.add(line)
                reserved.update(targets)
                if verb=='scout':
                    scouts.append(len(out))
                for key in list(self.routes):
                    if set(key).intersection(units):
                        del self.routes[key]
                if verb=='patrol':
                    self.routes[tuple(units)]=[path,0,s['frame']]
                out.append(req)
                if count>1:
                    extras.append((idx,req,count-1))
            except ValueError as exc:
                errors.append([idx,str(exc)])
        # Each distinct command gets a slot before any repeated production.
        # Fill remaining engine slots round-robin across independent lines.
        while extras and len(out)<32:
            pending=[]
            for idx,req,n in extras:
                if len(out)<32:
                    out.append(req)
                    n-=1
                if n:
                    pending.append((idx,req,n))
            extras=pending
        errors.extend([idx,f"批次已满，{req['product']}少排{n}件"] for idx,req,n in extras)
        return out,errors,scouts

    def advance(self,s,limit=32):
        own={u['id']:u for u in by_side(s,0)}
        self.groups={k:[i for i in ids if i in own] for k,ids in self.groups.items() if any(i in own for i in ids)}
        orders=[]
        for ids,(path,n,start) in list(self.routes.items()):
            team=[own[i] for i in ids if i in own]
            if not team or s['frame']-start>1200:
                del self.routes[ids]
            elif s['frame']-start>=24 and math.dist(center(team),path[n])<=4:
                n=(n+1)%len(path)
                self.routes[ids]=[path,n,s['frame']]
                orders.append(dict(op='attack_move',units=[o['id'] for o in team],cell=path[n]))
                if len(orders)==limit:
                    break
        return orders
