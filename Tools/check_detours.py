"""Read-only replay of the movement timeout on recorded VERA bot snapshots."""
from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'AI'))
from battle_map import Grid
from column_route import MarchProgress, center
from unit_roles import profile


def rows(folder,name):
    with (folder/(name+'.jsonl')).open('rb') as source:
        for n,line in enumerate(source,1):
            if line.strip():
                try:
                    yield json.loads(line)
                except ValueError as exc:
                    raise ValueError(f'{name}.jsonl 第 {n} 行无法读取') from exc


def blocked_legs(folder):
    """Include each recall once, retaining only its final phase and waypoint."""
    leg=[]
    previous=None
    for row in rows(folder,'combined_arms'):
        force=row.get('plan',{}).get('主力')
        force=force if isinstance(force,dict) else {}
        phase=force.get('阶段')
        key=(phase,force.get('当前点'))
        if phase=='回撤' and force.get('撤回原因')=='队形分散或推进受阻':
            if not previous or previous[0]!='回撤':
                yield leg,row['frame']
        if key!=previous:
            leg=[]
        if phase in ('集结','推进','攻坚'):
            leg.append(row)
        previous=key


def accepted(folder):
    acks=defaultdict(dict)
    for row in rows(folder,'receipts'):
        ack=row.get('ack') or {}
        for order,status in zip(row['orders'],ack.get('statuses',())):
            if status=='Ok' and order['op'] in ('attack_move','move'):
                key=(order['op'],tuple(order['cell']),tuple(sorted(order['units'])))
                acks[row['frame']][key]=ack['frame']
    return acks


def replay(leg,end,grid,acks,movement):
    if not leg:
        return None
    start=leg[0]['frame']
    force=leg[0]['plan']['主力']
    prefix=f"F{start}–{end}  {force['阶段']}  编队 {force['兵力']}"
    issued={}
    goals=set()
    for r in leg:
        for o in r.get('orders',()):
            if o['op'] not in ('attack_move','move') or grid.percent(o['cell'])!=force['当前点']:
                continue
            key=(o['op'],tuple(o['cell']),tuple(sorted(o['units'])))
            stamp=acks[r['frame']].get(key)
            if stamp is not None and stamp<end:
                goals.add(tuple(o['cell']))
                for i in o['units']:
                    issued.setdefault(i,stamp)
    tracker=MarchProgress()
    steps=[]
    samples=[]
    for obs in movement:
        f=obs['frame']
        if not start<=f<end:
            continue
        team=[dict(id=u[0],type=u[1],cell=u[2],moving=u[4]) for u in obs['units']
              if issued.get(u[0],end)<=f and u[3]>0 and not profile(u[1]).air]
        if not team:
            continue
        samples.append((f,len(team),center(team)))
        if tracker.advanced(f,team):
            steps.append(f)
    if len(samples)<2 or len(issued)!=force['兵力']:
        return None
    ticks=[start,*steps,end]
    longest=max(b-a for a,b in zip(ticks,ticks[1:]))
    counts=[x[1] for x in samples]
    (first,_,p),(last,_,q)=samples[0],samples[-1]
    size=str(min(counts)) if min(counts)==max(counts) else f"{min(counts)}–{max(counts)}"
    evidence=[
        f"{prefix}  同目标已受理 {len(issued)}  地面 {size}  目的格 {', '.join(map(str,sorted(goals)))}",
        f"  {len(samples)} 份位置样本  队伍中位格 F{first} {p} → F{last} {q}",
        f"  新进展 {len(steps)} 次  最长间隔 {longest} 帧  撤回前间隔 {end-ticks[-2]} 帧",
        '  进展帧  '+(', '.join(map(str,steps)) or '无')]
    return longest,evidence


def report(folder):
    grid=Grid.read(folder/'spawnmap.ini')
    legs=list(blocked_legs(folder))
    acks=accepted(folder)
    movement=list(rows(folder,'movement'))
    events=[]
    gaps=[]
    for n,(leg,end) in enumerate(legs,1):
        output=replay(leg,end,grid,acks,movement)
        if output is None:
            events.append(f'{n:02}  F{end} 回撤前的同目标指令或位置样本不足，无法复核')
            continue
        longest,evidence=output
        gaps.append(longest)
        events.extend([f'{n:02}  {evidence[0]}',*evidence[1:]])
    lines=['VERA  |  行军受阻回放',folder.name,'',
           f'旧局因队形分散或推进受阻回撤 {len(legs)} 次，证据完整 {len(gaps)} 次。',
           f'按当前 MarchProgress 回放，其中 {sum(g<=480 for g in gaps)} 次未超过 480 帧无进展阈值。']
    if gaps:
        lines.append(f'这些路段的最长进展间隔为 {max(gaps)} 帧。')
    return '\n'.join([*lines,'',
        '复核范围',
        '每次只检查撤回前最后一个连续阶段和路点。按 combined_arms 指令、spawnmap.ini 的当前点、',
        'receipts 同帧同操作同目标同一批 ID 的 Ok 回执匹配，受理后才从 movement 读入存活地面成员。',
        '地面含两栖和悬浮单位。中位格只展示位置变化，判定依据是各 ID 的新位移。最长间隔包括首尾两段。',
        '日志是离散采样，无法重建两次采样之间的每帧。这里仅复核 480 帧位移超时，',
        '不模拟新路点、编队到位、交战、补给或其他撤回条件，不能推断过桥、摧毁目标或胜负。','',
        *events])


if __name__=='__main__':
    parser=ArgumentParser(description='离线复核一局历史行军的 480 帧受阻条件。只读取日志，输出到终端。')
    parser.add_argument('run',type=Path,help='AI/runs 下具体一局的目录')
    args=parser.parse_args()
    try:
        print(report(args.run))
    except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
        parser.error(f'对局记录不完整或格式不支持，{exc}')
