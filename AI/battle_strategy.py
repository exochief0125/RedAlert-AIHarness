"""Compact, seat-visible choices for one independent strategic review."""
from collections import Counter
from math import dist
import json
import re

from battle_map import region
from base_readiness import counters
from expansion import sites
from front_intel import assess, SITE_KIND
from high_ground import approach
from production import title
from super_build import SuperBuild
from unit_roles import profile
from war_lessons import relevant

REVIEW_ROLE="""你是《心灵终结》战略指挥官。真人队友当前任务优先，停攻或玩家接管时不选主攻。旧聊天和往局仅供参考。实力是可见下限，未见不等于没有。T是战区，每轮重排。看本轮实攻和敌生产区，计划不等于已执行。
优先侦察并为下一波选定敌基地生产区。尽快攀科技，持续补满200人的装甲、远炮、反步反甲、防空混编。系统在整队到位后一次攻击移动。当前玩家指令优先，停攻或撤退立即执行，保持待命至玩家明确解除。没有玩家改令时，已出发波次的目的地绝对锁定，沿途交火由引擎接管，直至该波全灭，任何情况都不改点、不撤退、不抽兵。新战略、换线、增援和下文的受挫调整只用于尚未出发的部队。下一波继续攒兵，留守应对基地威胁。
战区消失、敌军离开视野不等于歼灭。出生候选不是敌情。单兵反复未探明就用侦察技能、飞机或小队绕侧核实。多敌时分清哪家仍未探明，不因局部清空宣称胜利。
本局攻势受挫按实际敌方据点累计。三次受挫就暂停同案，优先另选战区，或侦察后实质改变火力。换楼、改打法名称、补同种兵不算改变。
「往局经验」只供对照。比较本局敌情、兵力和经济，符合才借鉴，异阵营只借战法。开局先验证旧经验，局中结合上波结果说明为何沿用或调整。旧敌情不可当成现状，不能从剩余人数推算击杀。
先看本波选兵和上波主力。对照已解锁未上场的兵种和目标防守，点名能补短板的搭配。不要照抄上局常用组合。先区分没到和打不动。未接敌先换集结地或入口。接敌重损时结合阵营打法参考、兵力质量和敌克制判断同波规模。轻装多且缺前排要攒更大一波并补可承伤装甲和攻城，点名可造的增援。目标修回满血时找主力能跟进的产线。玩家命令优先。
优先比较已探通路。绕坡过桥短时远离敌军不算受阻。未探通先侦察。两翼可通可夹击，空虚处可突袭。夺点特袭不必停主力，择机开分矿。
先看侧翼预备队能否解围。空坦克堡没火力，固定盲区可能有机动守军。按己方或盟友缺口补兵，空袭补防空，装甲补反甲。能用现役就用。区分停电、堵塞和缺兵。同类工厂加速串行生产，堵塞积兵先疏导。资金持续积压、车厂忙、前线缺甲时优先扩车，先开独立空军线。地面未探通不等于无法到达，先侦察引路，不把沿路游兵当作最终目标。
第一行【主攻T编号 备用T编号 打法 其余可选代号】，用空格分隔。只选确有依据的项，不用凑齐。打法可选歼敌/夹击/突袭/稳推，可加换线、顺路高地或驻楼。增援最多两种可造代号，缓训表示先消化现役。扩产与开分矿只能选当轮候选代号，工程和特遣也仅限给出的选项。已有的任务继续执行，无需重复指定。括号外用一两句中文说明关键判断和变化条件，70字以内。不要JSON、前言、思维过程或清单。"""
LABEL={'inf':'反步','armor':'反甲','siege':'攻城','aa':'防空','support':'支援','special':'特种'}
PRODUCTION={'扩步':'Infantry','扩车':'Vehicle','不扩':'hold'}
METHODS=('正面','换线','高地','驻楼')
PROJECTS={'YAVULT':'合成缸解锁狂兽反甲','NACLON':'克隆缸补步兵'}
FUNCTIONS={'YURIPR':'心控','YURI':'心控','MIND':'群体心控','TELE':'磁控牵制装甲','DISK':'空中干扰'}
TAG=re.compile(r'^[\s*]*[【\[]([^】\]\n]{1,100})[】\]]')
HEADING=re.compile(r'(?:主攻)?(T[1-9][0-9]*)(?:\s+(?:备用|备选|次选)?(T[1-9][0-9]*))?'
                   r'\s+(歼敌|夹击|突袭|稳推)(?:\s+(正面|换线|顺路高地|高地|驻楼))?')


def public_choice(decision):
    """Raw route cells stay in the executor. Show only screen positions to the model."""
    return {k:v for k,v in decision.items() if k not in ('site','area','next_area','target','expansion')}


def public_report(report):
    if not report or not report.get('决策'):
        return report
    return dict(report,决策=public_choice(report['决策']))


def _match(fronts,area):
    """A T number is valid for one review only. Never join by sector name alone."""
    if area and area.get('center'):
        return next((key for key,row in fronts.items()
                     if row['area']['center']==area['center']
                     and row['area'].get('owner')==area.get('owner')),None)


def _adapt(s,plan,funds,primary,intel,last):
    """Evidence and alternatives, leaving the objective and purchase to the model."""
    roles=[]
    tips=[]
    readiness=intel.get('基地态势') or {}
    if readiness.get('离线炮塔'):
        tips.append('炮塔离线，先查供电和受损')
    for _,_,kind,n,covered in readiness.get('受压_区域设施来向敌兵估计可应对火力',()):
        if n>covered:
            roles.append({'步':'inf','车':'armor','空':'aa'}[kind])
    if any(r['failed'] for r in last):
        if any(r.get('stall') for r in last):
            tips.append('上波有行进受阻，先查路线和出口')
        else:
            tips.append('对照上波战损和守军，复核兵种与入口')
    if primary:
        enemy=primary['据点'][3]
        if isinstance(enemy,dict):
            for k,role in (('空','aa'),('车','armor'),('步','inf'),('地防','siege')):
                if enemy.get(k,0)>plan.reserve[role]:
                    roles.append(role)
            if enemy.get('防空',0)>=3:
                tips.append('该区防空密集，避免单派空军')
    if (s.get('traffic') or {}).get('拥堵点数'):
        tips.append('出兵口受阻，先疏导再评估扩厂')
    options=counters(roles,plan,funds)
    out={}
    if tips:
        out['复核重点']=tips[:3]
    if options:
        out['缺口补兵备选_资金够单批']=options
    return out


def notes(s,field,book,grid):
    plan=field.plan
    counts=plan.own
    rows={}
    for t,line in sorted(plan.options.items()):
        p=profile(t)
        roles=FUNCTIONS.get(t) or ('空' if p.air else '')+''.join(
            LABEL[r] for r in LABEL if r in p.roles)
        rows[t]=[title(t) or t,roles,plan.prices[t],counts[t],max(0,plan.stock[t]-counts[t])]
    funds=SuperBuild._funds(s)
    projects={t:v for t,v in PROJECTS.items() if t in plan.prices and not counts[t]
              and funds>=plan.prices[t]+5000 and not (t=='NACLON' and plan.hold)}
    last=field.wave.lessons
    blocked=[row['cell'] for row in last if s['frame']-row['frame']<4800 and row['failed']]
    fronts,intel=assess(s,book,grid,blocked)
    # The selected doctrine can differ from the sector the wave actually
    # entered. Bind the latter only for live advances, never a returning wave.
    wave=field.wave
    controlled=field.hold or (s.get('forces') or {}).get('主力') in ('遵令暂停主动进攻','由玩家总攻接管')
    active=None
    if not controlled and wave.members and wave.front and wave.phase!='回撤':
        area=wave.front.area
        target=wave.target or {}
        if 'owner' not in area and target.get('cell')==area.get('center'):
            area=dict(area,owner=target.get('owner',target.get('house')))
        active=_match(fronts,area)
    # T1 can be a lone patrol. Preserve the local facts on each row without
    # presenting the first item in a changing list as an order to the army.
    intel.pop('建议',None)
    if active:
        intel['本波实攻']=active
    for key,row in fronts.items():
        anchor=book.contacts.get(row.get('id'),{})
        if SITE_KIND.get(anchor.get('type')) in ('yard','factory','barracks'):
            field_name='敌生产区' if anchor.get('current') else '生产区待核实'
            intel.setdefault(field_name,[]).append(key)
    from column_route import approaches
    if paths:=approaches(s,plan.homes,fronts,grid):
        intel['主基地至各战区已探通路']=paths
    out={'可造代号_名称职能单价现役排队':rows,'扣除订单后资金':funds,
         '基地可用火力_一人可兼多职':{LABEL[k]:plan.reserve[k] for k in ('armor','inf','siege','aa')},
         '串行订单_队首和总件数':{k:[f['type'],f.get('queued',1)] for k,f in s['factories'].items()
                             if f.get('type') and k in ('Infantry','Vehicle','Building')},
         '可选工程':projects,
         '目标':fronts,'战场实力':intel,'_controlled':controlled,
         '上波结果':[dict(row['summary'],帧=row['frame'],方向=region(grid.percent(row['cell'])) if grid else '')
                     for row in list(last)[-3:]]}
    if setbacks:=field.wave.history.report(grid):
        out['本局攻势受挫']=setbacks
    primary=fronts.get(active) or next(iter(fronts.values()),None)
    out.update(_adapt(s,plan,funds,primary,intel,[r for r in last if 0<=s['frame']-r['frame']<7200][-3:]))
    if field.high_offer and plan.homes:
        hint=field.high_offer.copy()
        # Only suggest a base on the same front as the observed vantage.
        nearby=[(dist(v['据点'][1],hint['高地候选']),key) for key,v in out['目标'].items()
                if v['据点'][2]=='可见' and '近期受阻' not in v['据点']]
        for _,key in sorted(nearby):
            goal=fronts[key]['area']['center']
            if any(approach(s,grid,h,goal,hint) for h in plan.homes):
                out['高地机会']=dict(hint,相邻据点=key)
                break
    if cover:=s.get('support',{}).get('驻军',{}).get('驻楼侧后支援机会'):
        out['驻楼机会']=cover
    if info:=s.get('forces',{}).get('建设研判'):
        out['扩产条件']=info
    expansion=['不扩']
    if funds>=8000 and not plan.hold:
        for key,line in (('扩车','Vehicle'),('扩步','Infantry')):
            if s['factories'].get(line,{}).get('queued',0)>=3:
                expansion.append(key)
    out['厂房扩产可选']=expansion
    if spec:=s.get('forces',{}).get('特遣分队'):
        out['特遣分队']=spec
    if construction:=field.expansion.summary():
        out['分矿进度']=construction
    if not field.expansion.job and not field.hold:
        out['_sites']=sites(s,grid,plan)
        out['分矿候选_方位位置方式成本矿样值']={k:v['label'] for k,v in out['_sites'].items()}
    return out


def review_choices(text,options):
    """Bind a leading tag or a complete tactical heading to this review's offers."""
    if not options:
        return {}
    targets=options.get('目标',{})
    if tag:=TAG.match(text):
        words=re.split(r'[\s,，、|/；;→>：:]+',tag[1].strip().upper())
    else:
        # A bare or bold title can only choose fronts and tactics. Never scan
        # the explanation for a second choice, construction or production.
        line=text.partition('\n')[0].strip().upper()
        if line.startswith('**') and line.endswith('**'):
            line=line[2:-2].strip()
        title=HEADING.fullmatch(line)
        if not title or options.get('_controlled'):
            return {}
        primary,backup,maneuver,method=title.groups()
        if primary not in targets or backup and (backup not in targets or backup==primary):
            return {}
        words=[word for word in (primary,backup,maneuver,method) if word]
    picked={}
    units=[]
    fronts=[]
    autonomous=not options.get('_controlled')
    for word in words:
        # A missing/invalid main objective is not permission to switch lines.
        if not fronts and word.startswith(('备选','次选','备用')):
            continue
        word=re.sub(r'^(?:主攻|备选|次选|备用)(?=T\d+$)','',word)
        if not fronts and (word=='无主攻' or re.fullmatch(r'T\d+',word) and word not in targets):
            # An unlabelled second T or a high-ground hint cannot rescue a bad primary.
            autonomous=False
        if word=='顺路高地':
            word='高地'
        if autonomous and word in targets:
            if word not in fronts:
                fronts.append(word)
        if autonomous and word in ('歼敌','夹击','突袭','稳推'):
            picked.setdefault('maneuver',word)
        if word in ('特袭','铁幕车','夺点','留守') and (
                word=='留守' or word in options.get('特遣分队',{}).get('可选',())):
            picked.setdefault('special',word)
        if word in options.get('_sites',{}):
            picked.setdefault('expansion',options['_sites'][word])
            picked.setdefault('分矿',picked['expansion']['label'][:2])
        if word in options.get('可造代号_名称职能单价现役排队',{}) and len(units)<2 and word not in units:
            units.append(word)
        if word in options.get('可选工程',{}):
            picked.setdefault('project',word)
        if word in PRODUCTION and word in options.get('厂房扩产可选',PRODUCTION):
            picked.setdefault('capacity',PRODUCTION[word])
        if word=='缓训':
            picked['regroup']=True
        if autonomous and word in METHODS and (word not in ('高地','驻楼') or options.get(word+'机会')):
            picked.setdefault('method',word)
    if units:
        picked['prefer']=units
    if picked.get('method')=='高地':
        hint=options['高地机会']
        link=hint.get('相邻据点')
        if link in targets and (not fronts or fronts[0]==link):
            if not fronts:
                fronts.append(link)
            picked['site']=hint.copy()
        else:
            picked.pop('method')
    if fronts:
        primary=targets[fronts[0]]
        picked['据点']=primary['据点'][:2]
        if primary.get('id') is not None:
            picked['target']=primary['id']
        if primary.get('area'):
            picked['area']=primary['area']
        if len(fronts)>1:
            other=targets[fronts[1]]
            picked['备选战区']=other['据点'][:2]
            if other.get('area'):
                picked['next_area']=other['area']
    return picked


def review_messages(packet,plan,prior,intel,options,context):
    """Never drop the recent outcome, the current alternatives or the player's task."""
    live=intel.current if intel else {}
    econ=packet.get('经济',{})
    traffic=packet.get('出兵与通行',{})
    forces=packet.get('混编与出击',{})
    info={'帧':packet['帧'],'任务':str(packet.get('任务',''))[:140],
          '玩家优先任务':str(packet.get('玩家优先任务',''))[:120],
          '当前战术':str(plan)[:60],
          '复核原因':getattr(intel,'reason',''),
          '资金':packet.get('资金'),'供电和用电':packet.get('电力产耗'),
          '经济':{k:econ[k] for k in ('资金净变化','统计帧数','在产实际欠款','排队按现价合计','矿车数','矿场数') if k in econ},
          '出兵与通行':{k:traffic[k] for k in ('拥堵点数','近600帧厂旁新生') if k in traffic},
          '战况':{k:forces[k] for k in ('本波选兵','阵营打法参考','装甲前排_可用在产目标','近期敌兵车空','基地附近未编入主力','兵营与战车厂','主力','侧翼预备队',
                '公开出生候选_尚未探明','战略补兵已获回执','暂缓常规补兵','步兵最近下单','车辆最近下单') if k in forces},
          '近期变化':live.get('近期变化',{}),
          '可见敌兵种':{title(t) or t:n for t,n in Counter(packet.get('敌方数量',{})).most_common(16)},
          '敌军分布':live.get('兵力',{}).get('可见敌军含共享',{}).get('主要分布'),
          '战区编号_区域位置侦察敌情与机会':{
              k:v['据点']+([v['主力型号']] if '主力型号' in v else [])+[v.get('建议','')]
              for k,v in options.get('目标',{}).items()}}
    info.update({k:v for k,v in options.items() if k!='目标' and not k.startswith('_') and v})
    # Do not replay stale T numbers or inferred enemy losses as fresh facts.
    if not options.get('_controlled') and prior:
        previous=_match(options.get('目标',{}),prior.get('决策',{}).get('area'))
        if previous and previous!=options.get('战场实力',{}).get('本波实攻'):
            info['原主攻现编号']=previous
    if lessons:=relevant(context,packet):
        info['可比往局_仅作假设']=lessons
    if context and context.get('往局经验'):
        info['往局经验']=context['往局经验']
    if context and context.get('本局协作自报'):
        info['本局协作自报']=context['本局协作自报']
    if context and context.get('玩家长期偏好'):
        info['玩家长期偏好']={k:v[:80] for k,v in list(context['玩家长期偏好'].items())[:3]}
    if context and context.get('协作备忘'):
        info['协作备忘']=str(context['协作备忘'])[:180]
    if intel:
        progress=intel.progress()
        if progress:
            info['执行反馈']={k:v for k,v in progress.items() if k!='近期决策'}
    def compact():
        return json.dumps({k:v for k,v in info.items() if v not in ('',None,{},[])},
                          ensure_ascii=False,separators=(',',':'))
    for k in ('执行反馈','敌军分布','玩家长期偏好','当前战术'):
        if len(compact().encode())<=4400:
            break
        info.pop(k,None)
    return [dict(role='system',content=REVIEW_ROLE),dict(role='user',content=compact())]
