"""Read-only first-order replay. Does not infer battle outcomes or reveal later terrain."""
import json
from collections import Counter
from pathlib import Path
import sys
from battle_map import Grid
from squad_micro import SquadMicro

def replay(wd):
    counts=Counter()
    def rows(kind):
        with (wd/(kind+'.jsonl')).open(encoding='utf8') as file:
            for line in file:
                yield json.loads(line)
    grid=Grid.read(wd/'spawnmap.ini')
    moves=list(rows('movement'))
    sightings=list(rows('observations'))
    for batch in rows('actions'):
        if batch.get('source')!='local_model':
            continue
        for action in batch['orders']:
            if action['op']!='attack_move' or len(action['units'])<4:
                continue
            frame=batch['frame']
            snap=next((r for r in reversed(sightings) if r['frame']<=frame),None)
            prev=next((r for r in reversed(moves) if r['frame']<=frame),None)
            if snap is None or prev is None:
                counts['缺样']+=1
                continue
            p=snap['packet']
            own={o[0]:dict(id=o[0],type=o[1],cell=o[2:4],hp=o[4],deployed=o[8],
                           kind=o[12],side=0) for o in p['我方']}
            if prev['frame']>=snap['frame']:
                moving={i:(t,pos,hp) for i,t,pos,hp,*_ in prev['units']}
                for i in list(own):
                    if i in moving and own[i]['type']==moving[i][0]:
                        own[i].update(cell=moving[i][1],hp=moving[i][2])
                    else:
                        own.pop(i)
            if not set(action['units'])<=own.keys():
                counts['缺样']+=1
                continue
            seen=[dict(side=2,id=i,cell=[x,y],hp=h) for i,t,x,y,h in p['可锁定敌方ID型号坐标血量']]
            tiles=p.get('附近地形',[])
            state=dict(objects=list(own.values())+seen,frame=frame,seat='ally',house=1,
                       bot=dict(active=True,human_house=0,domains=15,slot=2),
                       survey=dict(terrain=tiles,explored=[r[:2] for r in tiles]))
            micro=SquadMicro(grid)
            out,_=micro.batch(state,[action],[],{})
            assert len(out)==1 and out[0]['units']==action['units']
            if micro.pending:
                plan=micro.pending[0]
                assert tuple(action['cell'])==plan.goal
                counts[plan.phase]+=1
                if plan.phase!='冲锋' and counts[plan.phase]==1:
                    print(wd.name,frame,plan.phase,len(plan.members),list(plan.point),'->',action['cell'])
            else:
                assert out==[action]
                counts['原令']+=1
    return counts

if __name__=='__main__':
    runs=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'AI/runs'
    total=Counter()
    for d in sorted(runs.glob('*')):
        if ((d/'closed').exists() or (d/'spawn_result.json').exists()) and all(
                (d/(k+'.jsonl')).exists() for k in ('observations','actions','movement')):
            c=replay(d)
            print(d.name,dict(c))
            total.update(c)
    print('Total',sum(total.values()),dict(total))
