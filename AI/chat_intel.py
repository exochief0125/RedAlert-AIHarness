"""Read-only teammate briefing. No tactical prompt, command catalog or session writes."""
import json
import re
from collections import Counter, defaultdict

from battle_map import Grid, owner, region
from bot_rules import LANE_NAMES, STRUCTURES, factory_snapshot, lane
from economy import VEHICLE_PLANTS
from mission_intel import YARDS
from placement import relative
from player_intent import SPY_TYPES, parse, referenced_products, topic
from production import BARRACKS, TECH, title


def _name(code):
    return title(code) or code


def _where(grid, cell):
    p = grid.percent(cell)
    return [region(p), *p]


def _activity(rows, grid):
    # Panel receipts contain *raw* engine coordinates and transient object IDs.
    def destination(m):
        return '→ ' + str(grid.percent([int(m[1]), int(m[2])])) if grid else ''
    result = []
    for frame, kind, body in reversed(rows):
        if kind not in ('意图','计划','拦截','受理','拒绝','未确认','结果','在场'):
            continue
        body = re.sub(r'→\s*#\d+', '', body)
        body = re.sub(r'→\s*(\d+),(\d+)', destination, body)
        result.append([frame, kind, body[:80]])
        if len(result) == 6:
            break
    return result[::-1]


def _queues(s):
    result = {}
    for line, f in s.get('factories', {}).items():
        t = f.get('type')
        if not t:
            continue
        status = str(f.get('progress', '?')) + '%'
        if f.get('ready'):
            status = '待放置' if line in STRUCTURES else '首件待出厂'
        result[LANE_NAMES.get(line,line)] = dict(首件=_name(t), 状态=status,
                                                 含首件排队数=f.get('queued',1))
    return result


_FOLLOWUP = re.compile(r'进度|造|出厂|生产|排队|开工|解锁|好[了没吗]|多少[个名架辆]|几[个架辆名]|派了|去了|到了|有没|能出|出了|哪[个种]|它|这个|那个|呢|到底')


def _subject(s,question):
    # Several unread chat turns can share one request. Resolve an omitted
    # subject against the last named product, not a different factory queue.
    focus = s.get('order_focus') or ''
    for line in reversed(question.splitlines()):
        if named:=referenced_products(line,s):
            return topic(named),named
    if not _FOLLOWUP.search(question):
        return focus,[]
    if focus:
        return focus,referenced_products(focus,s)
    active = s.get('_priority_product')
    return (topic([active]),[active]) if active else ('',[])


def _production(s, wanted, own, question):
    """Read the actual order palette even when no copy has been produced yet."""
    if not wanted:
        return {}
    offers = {a['type']:a for a in s.get('buildable') or ()}
    factories = factory_snapshot(s) if s.get('factories') else {}
    active = s.get('_priority_product')
    # A stale priority (e.g. ZEP) is not a reason to promise fresh orders
    # when the player has switched to directing an existing squad.
    request = parse(question.splitlines()[-1],s) if active in wanted and offers else None
    missing = '未列入本席位可造项，原因未确认' if s.get('buildable') is not None else '本帧未取得可造列表，能否生产未确认'
    # No faction inference from a building name or from enemy units.
    unknown_spy = set(wanted).issuperset(SPY_TYPES) and not set(offers).intersection(SPY_TYPES)
    if unknown_spy:
        wanted = [t for t in wanted if t not in SPY_TYPES]
    rows = {}
    for t in wanted[:5]:
        spec = offers.get(t)
        row = dict(名称=_name(t),我方在场=own[t])
        if spec:
            line = lane(spec)
            row.update(当前='可造',单价=spec.get('cost'),产线=LANE_NAMES.get(line,line))
            factory = factories.get(line,{})
            head = factory.get('type')
            if head!=t:
                row['实时进度']='尚未开工，队首是'+_name(head) if head else '尚未开工，产线空闲'
                if head and active==t and request and request.product==t and not factory.get('ready'):
                    row['实时进度']=f'{_name(t)}尚未开工。将撤掉未完工的{_name(head)}，不等它造完。确认撤单后优先排{_name(t)}。'
        else:
            row.update(当前=missing)
        for line,f in factories.items():
            if f.get('type')==t:
                row['队首']=LANE_NAMES.get(line,line)
                row['实时进度']=('首件待放置' if line in STRUCTURES else '首件待出厂') if f.get('ready') else '队首在产'
            if n:=sum(n for code,n in f.get('排队明细',()) if code==t):
                row['队首之后数量']=n
                if f.get('type')!=t:
                    row['实时进度']='已排在'+_name(f['type'])+'之后，尚未开工'
        rows[t]=row
    facilities = {t:[_name(t),own[t]] for t in sorted(own) if t in VEHICLE_PLANTS or t in BARRACKS or t in TECH}
    result = dict(本帧品种=rows,我方已建兵营车厂和科技=facilities)
    if unknown_spy:
        result['间谍类']='本席位具体型号未确认。'+missing
    return result


def command_report(s,facts,question,mid):
    """One authoritative status for the question, independent of model recollection."""
    if re.search(r'[\n；;]|为什么|怎么|你觉得|如果|还是|顺便|另外|再帮|上次|之前|假设|为什么',question):return ''
    job=s.get('_player_order',{})
    current=mid==job.get('mid')
    product=s.get('_priority_product')
    rows=facts.get('生产核对',{}).get('本帧品种',{})
    if current and job.get('kind')=='kirov':
        n=sum(u['side']==0 and u['type']=='ZEP' and u.get('hp',0)>0 and not u.get('constructing')
              and not u.get('shared') for u in s['objects'])
        if n:
            return f'我有{n}架基洛夫，直接用现役飞艇执行轰炸，不等车厂。收到任务，还没确认命中。'
        return '我现在没有可调动的基洛夫，暂时无法轰炸。'
    if product in rows and (current and job.get('spy') or re.search('造不造|造了没|在造吗|造了[吗么]|开工了没|造好没|造好了吗|开始造了吗',question)):
        row=rows[product]
        name=row['名称']
        if facts.get('对话焦点')=='间谍' and name!='间谍':name='间谍（'+name+'）'
        status=row.get('实时进度','')
        if status=='队首在产':return f'{name}正在生产。'
        if status=='首件待出厂':return f'{name}已经造好，等出厂。'
        if '尚未开工' in status:
            action='出厂后我派去渗透。' if current and job.get('spy') else ''
            return f'我会优先造{name}。{status.rstrip("。")}。{action}'
        return f'{name}已记入优先任务，暂时不能确认开工。'
    return ''


def _area(question, grid, yards, objects):
    """A map corner, a point and an offset from a base are different queries."""
    point = re.search(r'(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*[,，]\s*(\d{1,3}(?:\.\d+)?)(?![\d.])', question)
    direction = re.search(r'(左上|右上|左下|右下|左|右|上|下)(?:角|方|侧|边|面|有)', question)
    if point:
        xy = [float(i) for i in point.groups()]
        if max(xy)>100:
            return '坐标超出全图0~100'
        label = '全图点'+str(xy)+'周围5个百分比点内'
        def inside(cell):
            return sum((a-b)**2 for a,b in zip(xy,grid.percent(cell)))<=25
    elif direction:
        side = '玩家' if re.search('我[们的]*基地|玩家|我家',question) else '我方'
        if re.search('基地|我家|你家',question) and not re.search('全图|地图',question):
            if not yards.get(side):
                return '当前没有观测到'+side+'建造厂'
            label = side+'首基地画面'+direction[1]+'方向'
            def inside(cell):
                return relative(yards[side][0],cell)==direction[1]
        else:
            label = '全图九宫格'+direction[1]
            def inside(cell):
                return region(grid.percent(cell))[2:]==direction[1]
    else:
        return None
    hits = Counter((owner(o),_name(o['type'])) for o in objects if inside(o['cell']))
    hostile=sum(n for (side,_),n in hits.items() if side=='敌方')
    return dict(范围=label,观测对象数=sum(hits.values()),可见敌方数量=hostile,
                真人队友的友军=[[t,n] for (side,t),n in hits.most_common(6) if side=='玩家'],
                常见对象=[[side,t,n] for (side,t),n in hits.most_common(6)])


def snapshot(s, packet, plan, report, activity, question):
    """Project one fresh seat observation, independently of the tactical turn."""
    index = packet.get('地图索引') or {}
    grid = Grid(**index['bounds']) if index.get('bounds') else None
    objects = [u for u in s['objects'] if u['side'] in (0,1,2,3)
               and (u.get('hp') or 0)>0 and not u.get('constructing')]
    counts = defaultdict(Counter)
    groups = defaultdict(lambda: [0]*4)
    yards = defaultdict(list)
    shared = 0
    for u in objects:
        side = owner(u)
        counts[side][u['type']] += 1
        if u['kind'] in (0,1,2,3):
            groups[side][u['kind']] += 1
        if u['kind']==3 and (u.get('yard') or u['type'] in YARDS):
            yards[side].append(u['cell'])
        if side=='敌方' and u.get('shared'):
            shared += 1
    power = s['power']
    facts = dict(观测帧=s['frame'], 口径='我方=AI，玩家=真人。仅当前存活已建，敌情含共享，未见不等于不存在；受理不等于完成。',
                 资金=s['money'], 电力产耗=power, 电力余量=power[0]-power[1],
                 在场兵车空建筑={k:groups[k] for k in ('我方','玩家','电脑盟友','敌方')},
                 共享敌方对象数=shared, 在产=_queues(s))
    # Answer the actual production question before optional battlefield details
    # consume the briefing budget. A missing unit in the field is not a tech lock.
    if orders:=s.get('standing_orders'):
        facts['当前玩家指令']=orders
    focus,wanted=_subject(s,question)
    if focus:
        facts['对话焦点']=focus
    if production:=_production(s,wanted,counts['我方'],question):
        facts['生产核对']=production
    # A current player assignment is live evidence, not a past chat promise.
    if packet.get('超武建设'):
        facts['超武建设']=packet['超武建设']
    if packet.get('出兵与通行'):
        facts['出兵与通行']=packet['出兵与通行']
    if priority:=s.get('player_priority') or packet.get('玩家优先任务'):
        facts['玩家优先任务']=priority
        facts['执行人']='我（AI席位），操作我自己的队列和单位。真人队友负责下令，不需要替我执行。'
    if grid:
        facts['地图坐标'] = '全图0~100，X向右、Y向下，左上[0,0]；相对方位按游戏画面'
        facts['建造厂位置'] = {k:[_where(grid,c) for c in v[:4]] for k,v in yards.items() if k!='中立'}

    # Admit complete facts in priority order. Never truncate encoded JSON, or
    # promote omitted details to zeroes. Reserve room for a compact core.
    def add(key, value, limit=4450):
        if value and len(json.dumps({**facts,key:value},ensure_ascii=False).encode())<=limit:
            facts[key] = value

    forces=packet.get('混编与出击') or {}
    if re.search('兵种|配兵|编队|出兵|组队|搭配|怎么造|老一套|为什么|打法|造什么|阵容',question):
        add('本波选兵',forces.get('本波选兵'))
    if not question or re.search('经验|教训|学到|学会|复盘|受挫|吃亏|上波|上一波|上次|战损|打法|怎么打|为什么|为啥|换线|改进|战略',question):
        # A large late-game force report may not fit. Preserve real outcomes before plans.
        add('混编与出击',{k:forces[k] for k in ('本局攻势受挫','上波结果','主力','战略采纳') if k in forces})
        if report and report.get('建议'):
            add('战略建议非结果',[report.get('观测帧'),report['建议'][:90]])
    if re.search('实力|谁强|谁弱|先打|局势|战区|哪家|势力|盟友|对手|威胁',question):
        add('各方可见实力',s.get('_balance'))
    if '混编与出击' not in facts and re.search('进攻|夹击|主力|战区|偷|特遣|突袭|工程师|占领|分矿|扩张|铁幕|海豹|过河|桥|绕路|地形|拉扯|坡口',question):
        add('混编与出击',{k:forces[k] for k in ('主力','特遣分队','分矿进度','战区动向') if k in forces})
    add('混编与出击',forces)
    add('据点与驻军',packet.get('据点与驻军'))
    if s.get('factories') and s.get('commitments'):
        tails={LANE_NAMES.get(k,k):[[_name(t),n] for t,n in f['排队明细']]
               for k,f in factory_snapshot(s).items() if f.get('排队明细')}
        add('队首之后按顺序',tails,2500)

    eco = packet.get('经济', {})
    add('经济', {k:eco[k] for k in ('矿车数','矿场数','资金净变化','统计帧数','在产实际欠款',
                                 '排队按现价合计','在产已知剩余费用估算','未计价排队件数') if k in eco})
    if plan:
        add('当前计划非结果', plan[:100])
    feed = packet.get('实时任务情报') or {}
    mission=packet.get('任务') or ''
    add('任务',str(mission.get('briefing','') if isinstance(mission,dict) else mission)[:240])
    add('倒计时', feed.get('倒计时'))
    add('本局战果', {k:s[v] for k,v in [('击杀','kills'),('损失','losses')] if type(s.get(v))==int})
    for k in ('目标公告','阶段提示','近期消息'):
        if feed.get(k):
            add(k, [[f,str(t)[:80]] for f,t in feed[k][-2:]], 2400)

    codes = set(re.findall(r'[A-Z][A-Z_0-9]*', question.upper()))
    matched, partial = set(), set()
    for t in set().union(*counts.values()):
        label = _name(t).split('·')[0]
        if t in codes or (label!=t and label in question):
            matched.add(t)
        elif label!=t and len(label)>3 and label[:3] in question:
            partial.add(t)
    if '油井' in question or '油田' in question:
        matched.add('CAOILD')
    if grid:
        add('所问区域', _area(question,grid,yards,objects))
        if re.search('图|黑幕|侦[察查]|探索|探路|视野|左|右|方位',question):
            add('九区侦察_ABC上中下123左中右',packet.get('九区侦察'))
    for t in sorted(matched or partial)[:5]:
        units = sorted((u for u in objects if u['type']==t), key=lambda u:u['side'])
        row = dict(在场数={key:counts[key][t] for key in ('我方','玩家','电脑盟友','敌方','中立')})
        if grid:
            row['位置举例'] = [[owner(u), *_where(grid,u['cell'])] for u in units[:4]]
        add(f'{_name(t)}({t})', row, 3500)

    if grid:
        for side in ('我方','玩家'):
            if not yards.get(side):
                continue
            base = yards[side][0]
            enemies = sorted((u for u in objects if u['side']==2),
                             key=lambda u:sum((x-y)**2 for x,y in zip(u['cell'],base)))
            if enemies:
                enemy = enemies[0]
                add(side+'首基地最近可见敌情', [_name(enemy['type']),relative(base,enemy['cell']),
                                       *_where(grid,enemy['cell']), '共享' if enemy.get('shared') else '直接可见'])
        if yards.get('我方') and yards.get('玩家'):
            add('我方首基地在玩家首基地的方向', relative(yards['玩家'][0],yards['我方'][0]))
    rows = _activity(activity, grid)
    add('近期活动', rows[-3:])
    if re.search('刚才|做过|干了|行动|之前|为什么|派了|出过|下令|拒绝|历史|本局', question):
        add('近期活动', rows)
        add('本局累计', packet.get('本局累计'))
    add('建筑升级', packet.get('建筑升级'))
    add('分批待送非在产', packet.get('分批待送'))
    add('引擎在产及排队数量', eco.get('引擎在产及排队数量'))
    if report and report.get('建议'):
        add('战略建议非结果', [report.get('观测帧'),report['建议'][:90]])
    for side in ('我方','敌方','玩家','电脑盟友'):
        values = counts[side]
        for n in (24,8,3):
            key = side+'在场型号' + ('节选' if len(values)>n else '')
            add(key, [[_name(t),t,num] for t,num in values.most_common(n)])
            if key in facts:
                break
    add('近期活动', rows)
    add('本局累计', packet.get('本局累计'))
    return facts
