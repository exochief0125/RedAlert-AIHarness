"""Read-only local skirmish verification. Never imports the real game driver."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
from math import dist, isfinite
from pathlib import Path
import sys

POSTS={'NATBNK','NATBNKK'}
LIMITS=('波次按日志中进入集结、推进或攻坚的连续阶段计，战报缺失不代表无行动。'
        '实际推进仅统计攻移受理后、下一命令前且240帧内，向目的地接近至少3格的单位。'
        '旧局缺少编队ID时采用同批混编指令估计，可能含支援小队。'
        '同帧多令是复核线索，不能直接认定冲突。进驻只以驻车接口为据，旧局未知。'
        '不推断命令造成的击杀、战果或整局胜负。')


def point(p):
    return (isinstance(p,(list,tuple)) and len(p)==2 and
            all(isinstance(x,(int,float)) and isfinite(x) for x in p))


def read_run(folder):
    missing=[]
    malformed=0
    def rows(file):
        nonlocal malformed
        try:
            with (folder/(file+'.jsonl')).open('rb') as src:
                for raw in src:
                    try:
                        row=json.loads(raw)
                        if isinstance(row,dict) and type(row.get('frame'))==int:
                            yield row
                            continue
                    except (ValueError,UnicodeError):
                        pass
                    malformed+=1
        except OSError:
            missing.append(file)
    try:
        state=json.loads((folder/'state.json').read_bytes())
        if not isinstance(state,dict):
            raise ValueError
    except (ValueError,UnicodeError,OSError):
        state={}
        missing.append('state')
    forts=[u for u in state.get('objects',()) if u.get('side')==0 and u.get('type') in POSTS
           and not u.get('constructing') and (u.get('hp') or 0)>0]
    known={u['id'] for u in forts}
    claimed=sum(bool(u.get('bunker_occupant')) for u in forts)
    empty=sum(u.get('bunker_occupant')==0 for u in forts)
    traces=defaultdict(list)
    peak_posts=0
    got_posts=False
    for row in rows('movement'):
        posts=row.get('posts',())
        if 'posts' in row:
            peak_posts=max(peak_posts,sum(bool(p[1]) for p in posts if len(p)>=2))
            got_posts=True
            known.update(p[0] for p in posts if p)
        for u in row.get('units',()):
            if len(u)<3 or not point(u[2]):
                continue
            if u[1] in POSTS:
                known.add(u[0])
            traces[u[0]].append((row['frame'],u[2]))
    orders=defaultdict(list)
    actors=Counter()
    admitted=set()
    troops=0
    visits=0
    denied=0
    for row in rows('receipts'):
        frame=row['frame']
        status=(row.get('ack') or {}).get('statuses') or ()
        for index,order in enumerate(row.get('orders',())):
            op=order.get('op')
            if op=='enter' and order.get('target') in known:
                visits+=1
            for i in order.get('units',()):
                actors[frame,i]+=1
            if index>=len(status) or status[index]!='Ok':
                denied+=1
                continue
            if op=='queue':
                troops+=1
            for i in order.get('units',()):
                orders[i].append(frame)
                if op=='attack_move' and point(order.get('cell')):
                    admitted.add((frame,i,tuple(order['cell'])))
    def advanced(i,frame,goal):
        walk=traces[i]
        k=bisect_right(walk,frame,key=lambda r:r[0])
        if k==0 or frame-walk[k-1][0]>96:
            return False
        initial=dist(goal,walk[k-1][1])
        next_order=bisect_right(orders[i],frame)
        end=min(frame+240,orders[i][next_order] if next_order<len(orders[i]) else frame+240)
        for sample in range(k,len(walk)):
            now,pos=walk[sample]
            if now>end:
                break
            if initial-dist(goal,pos)>=3:
                return True
        return False

    waves=[]
    current=None
    names=Counter()
    sizes=[]
    detached=False
    has_members=False
    legacy=False
    for row in rows('combined_arms'):
        plan=row.get('plan') or {}
        army=plan.get('主力')
        phase=army.get('阶段') if isinstance(army,dict) else None
        if phase not in ('集结','推进','攻坚'):
            current=None
            continue
        if not current or phase=='集结' and '集结' not in current['phases']:
            current=dict(start=row['frame'],phases=set(),movers=set(),issued=set())
            waves.append(current)
        current['phases'].add(phase)
        if isinstance(army.get('兵力'),int):
            sizes.append(army['兵力'])
        if phase=='集结':
            continue
        detached|=bool(plan.get('特遣分队',{}).get('阶段')) if isinstance(plan.get('特遣分队'),dict) else False
        if army.get('战法'):
            names[army['战法']]+=1
        members=row.get('members')
        has_members|=isinstance(members,list)
        legacy|=not isinstance(members,list)
        for order in row.get('orders',()):
            if order.get('op')!='attack_move' or not point(order.get('cell')):
                continue
            for i in order.get('units',()):
                if isinstance(members,list) and i not in members:
                    continue
                frame=row['frame']
                if (frame,i,tuple(order['cell'])) in admitted and actors[frame,i]==1:
                    current['issued'].add(i)
                    if i not in current['movers'] and advanced(i,frame,order['cell']):
                        current['movers'].add(i)

    strategic=Counter(r.get('state') for r in rows('strategy_lane'))
    refused=sum(r.get('kind')=='refused' for r in rows('events'))
    first=[list(pair) for pair,n in actors.items() if n>1][:3]
    return {'对局':folder.name,'快照帧':state.get('frame'),
            '波次':len(waves),'推进或攻坚':sum(bool(w['phases']-{'集结'}) for w in waves),
            '峰值编队':max(sizes,default=0),'可核实位移波次':sum(bool(w['movers']) for w in waves),
            '单波最多向前位移':max((len(w['movers']) for w in waves),default=0),
            '位移依据':'同批估计' if legacy else '主力ID' if has_members else '无记录',
            '战法':list(names),'并行特遣记录':detached,
            '同帧多令单位次数':sum(n>1 for n in actors.values()),'样本帧和单位':first,
            '未获受理指令':denied,'引擎拒绝事件':refused,'生产受理':troops,
            '战略完成及总数':[strategic['ok'],sum(strategic.values())],
            '末帧碉堡总数_有车_无车_未知':[len(forts),claimed,empty,len(forts)-claimed-empty] if state else None,
            '驻车峰值':peak_posts if got_posts else None,'可辨驻车指令':visits,
            '不可读日志':missing,'跳过不完整行':malformed}


def display(r):
    print(f'\n{r["对局"]}  快照帧 {r["快照帧"] or "未知"}')
    print(f'  波次 {r["波次"]}，进入推进或攻坚 {r["推进或攻坚"]}，峰值编队 {r["峰值编队"]}。'
          f'有前进位移 {r["可核实位移波次"]} 波，单波最多 {r["单波最多向前位移"]} 人（{r["位移依据"]}）。')
    print('  战法', '、'.join(r['战法']) or '未记录','  同期特遣队', '有记录' if r['并行特遣记录'] else '未记录')
    print('  同帧多令',r['同帧多令单位次数'],'人次，样本[帧,单位]',r['样本帧和单位'],
          '  未获受理指令',r['未获受理指令'],'  引擎拒绝事件',r['引擎拒绝事件'])
    print('  战略完成/总数','/'.join(map(str,r['战略完成及总数'])),'  生产受理',r['生产受理'])
    print('  末帧碉堡 总数/有车/无车/未知','/'.join(map(str,r['末帧碉堡总数_有车_无车_未知'] or ['未知'])),
          '  驻车峰值',r['驻车峰值'] if r['驻车峰值'] is not None else '未知',
          '  可辨驻车指令',r['可辨驻车指令'])
    if r['不可读日志'] or r['跳过不完整行']:
        print('  证据不完整，以下缺失项的零值不可采信',r['不可读日志'],'  跳过行数',r['跳过不完整行'])


def main(argv=None):
    parser=argparse.ArgumentParser(description='从独立版 AI/runs 只读复核最近的本地 AI 对局，不启动游戏或访问网络。',epilog=LIMITS)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1],help='MentalOmega-VERA 根目录，默认脚本所属独立版')
    parser.add_argument('-n','--last',type=int,default=3,help='最近几局，默认 3')
    parser.add_argument('--json',action='store_true',help='只输出 JSON 到标准输出')
    args=parser.parse_args(argv)
    if args.last<1:
        parser.error('局数必须为正整数')
    dirs=sorted((p for p in (args.root/'AI'/'runs').glob('team-*') if p.is_dir()),reverse=True)
    if not dirs:
        parser.error('未找到 AI/runs/team-* 对局目录')
    data=[read_run(folder) for folder in dirs[:args.last]]
    if args.json:
        print(json.dumps(dict(对局=data,说明=LIMITS),ensure_ascii=False))
    else:
        for item in data:
            display(item)
        print('\n核验边界',LIMITS)


if __name__=='__main__':
    if sys.stdout.encoding:
        sys.stdout.reconfigure(encoding='utf-8')
    main()
