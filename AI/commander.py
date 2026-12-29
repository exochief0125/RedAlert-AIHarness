from settings_mo import auth
"""A loopback-only mission commander. The model selects a concrete operation.
The executor resolves live unit ids and keeps enforcing the selected objective."""
from collections import Counter
from pathlib import Path
import json
import math
import queue
import re
import threading
import time

import requests
from mission_memory import MissionMemory, BASES, CORE
from agent import Defense, by_side, read, record, report, send

from settings_mo import read as launcher_settings
ENDPOINT=launcher_settings()['base_url']
PENTAGON = {'CAWA2A', 'CAWA2B', 'CAWA2C', 'CAWA2D'}
ASSAULT = {'ETNK','ETNK2','FV','MTNK','AHMV','ABRM','AERO','GGI','E1','GHOST','TANY','SNIPE','JUMPJET'}
ARMOR = {'ETNK','ETNK2','MTNK','ABRM','AHMV'}
AA = {'GGI','FV','AERO','JUMPJET'}
ROLE = """你是即时战略游戏的任务指挥官。阅读简报，把正式任务目标置于歼敌数量之上。
按任务、保护对象血量、可见威胁和现有兵力，选择最合适的一项作战方案。
防守任务优先保护指定建筑；进攻任务优先打击指定敌军，未发现目标则侦察。
进攻时若尚无基地情报，主动派侦察队揭开未知区域，避开近期无效路线。
战车工厂、建造厂是前线基地的关键目标。已发现目标时避免重复盲探，按简报选择攻击或拦截。
共享视野是玩家提供的情报。历史记录不表示当前可见，失去目标后先复查。只回复所选方案的一个大写英文字母。不要解释，不要输出其他文字。"""


def config():
    return launcher_settings()


def key(cfg):
    if not cfg.get('key_file'):
        return ''
    # Use the whole file as a single token. Only remove file encoding and trailing line breaks.
    token=Path(cfg['key_file']).read_text(encoding='utf-8-sig').rstrip('\r\n')
    if not token or not token.isascii() or any(ord(c)<33 or ord(c)>126 for c in token):
        raise ValueError('expected one plain API key')
    return token


def stream_answer(cfg, prompt, role, max_tokens, metrics=None):
    """Measure transport, first actual text and API-reported tokens separately."""
    def elapsed():
        return round(time.monotonic()-started,3)

    body={'model':cfg['model'],'messages':[{'role':'system','content':role},
          *cfg.get('_prior_turns',()),{'role':'user','content':prompt}],'stream':True,'temperature':0,
          'max_tokens':max_tokens,'chat_template_kwargs':{'enable_thinking':False},'reasoning_effort':'none'}
    if metrics is not None:
        body['stream_options']={'include_usage':True}
    if audit:=cfg.get('_audit'):
        ok=audit(cfg['_frame'],cfg.get('_kind','决策'),body)
        if metrics is not None:
            metrics['request_saved']=ok
    if cfg.get('_map_png'):
        from vision_lane import attach
        attach(body,cfg,metrics)
    limit=cfg['timeout_seconds']
    first_limit=min(limit,cfg.get('first_text_seconds',limit))
    started=time.monotonic()
    with requests.Session() as client:
        client.trust_env=False
        with client.post(ENDPOINT+'/chat/completions',json=body,
                         headers=auth(cfg,key),allow_redirects=False,
                         stream=True,timeout=(4,first_limit)) as response:
            if metrics is not None:
                metrics.update(headers_s=elapsed(),status=response.status_code)
            if response.status_code!=200:
                raise requests.HTTPError(str(response.status_code),response=response)
            text=''
            for line in response.iter_lines(chunk_size=64):
                if time.monotonic()-started > (limit if text else first_limit):
                    raise TimeoutError()
                if not line.startswith(b'data:'):
                    continue
                data=line[5:].strip()
                if data==b'[DONE]':
                    break
                item=json.loads(data)
                if metrics is not None:
                    usage=item.get('usage') or {}
                    t=item.get('timings') or {}
                    for k,n in [('input_tokens',usage.get('prompt_tokens')),
                                ('cached_tokens',(usage.get('prompt_tokens_details') or {}).get('cached_tokens')),
                                ('output_tokens',usage.get('completion_tokens')),
                                ('prompt_ms',t.get('prompt_ms')),('decode_ms',t.get('predicted_ms'))]:
                        if isinstance(n,(int,float)):
                            metrics[k]=n
                choices=item.get('choices')
                if choices:
                    if metrics is not None and choices[0].get('finish_reason'):
                        metrics['finish_reason']=choices[0]['finish_reason']
                    chunk=choices[0].get('delta',{}).get('content') or ''
                    if metrics is not None and chunk and not text:
                        metrics['first_text_s']=elapsed()
                    text+=chunk
            if metrics is not None:
                metrics['http_s']=elapsed()
                if 'cached_tokens' in metrics and 'input_tokens' in metrics:
                    metrics['fresh_tokens']=metrics['input_tokens']-metrics['cached_tokens']
    return text


def choose(cfg, prompt, letters):
    text=stream_answer(cfg,prompt,ROLE,24)
    answer=re.fullmatch(r'\s*([A-Z])[.。]?\s*',text)
    if not answer or answer[1] not in letters:
        raise ValueError('invalid mission choice')
    return answer[1]


def center(objects):
    return [round(sum(o['cell'][d] for o in objects)/len(objects)) for d in range(2)]


def targets(s):
    # No knowledge of unrevealed bases or map triggers.
    return [o for o in by_side(s,2) if o['type'] and not o['type'].startswith(('CA','PDPLANE','CIV'))]


def troops(s):
    return [o for o in by_side(s,0) if o['type'] in ASSAULT and o['kind'] in (0,1)]


def landmarks(s):
    return [o for o in s['objects'] if o['type'] in PENTAGON and o['hp'] and o['hp']>0]


def distance(o,cell):
    return math.dist(o['cell'],cell)


def recon(s, step):
    # Public dimensions of Low Rider, no enemy spawns. Approach the centre in stages.
    force=troops(s)
    scouts=sorted(force,key=lambda o:(o['type'] not in ARMOR,o['id']))[:2]
    origin=center(scouts)
    hub=[104,104] if s['seat']=='ally' else [113,110]
    waypoints=[hub,[hub[0]+20,hub[1]+22],[hub[0]+18,hub[1]+48],
               [hub[0]-6,hub[1]+62],[hub[0]-32,hub[1]+40],
               [hub[0]-50,hub[1]+12],[hub[0]-22,hub[1]-10],
               [hub[0]+10,hub[1]-40],[hub[0]+42,hub[1]-28],[hub[0]+54,hub[1]+4]]
    end=waypoints[step%len(waypoints)]
    length=max(1,math.dist(origin,end))
    return [round(a+(b-a)*min(1,30/length)) for a,b in zip(origin,end)]


def base_assets(s):
    return [o for o in by_side(s,0) if o['type'] in ('AMCV','GACNST','GAPILE','GAWEAP')]


def options(s,step=0,memory=None,skirmish=False):
    force=troops(s)
    cards={}
    if skirmish and (assets:=base_assets(s)):
        cards['H']=dict(mode='build',cell=center(assets),
            label='展开基地车，建立供电、兵营、矿厂和战车工厂，生产作战部队。')
    if not force:
        return cards
    home=landmarks(s)
    foes=targets(s)
    if home:
        anchor=min(home,key=lambda o:(o['hp']/max(1,o['max'] or 1),o['id']))
        danger=min(foes,key=lambda e:distance(e,anchor['cell']),default=None)
        cards['A']=dict(mode='protect',cell=anchor['cell'],target=anchor['id'],
            label=f"保卫五角大楼{anchor['type']}，步兵分区布防，机动队拦截逼近的敌军，保留守军。")
        if danger and distance(danger,anchor['cell'])<24:
            cards['A']['label']+=f"优先拦截{danger['type']}，距目标{round(distance(danger,anchor['cell']))}格。"
    if foes:
        # Offer distinct strategic and tactical targets, not a raw wall of ids.
        base=center(force)
        def priority(e):
            rank=CORE.index(e['type']) if e['type'] in CORE else (10 if e['kind']==3 else 11)
            return rank,distance(e,base)
        aim=min(foes,key=priority)
        def raid(obj):
            role=BASES.get(obj['type'],'')
            origin='玩家共享' if obj.get('shared') else '本方可见'
            return dict(mode='strike',cell=obj['cell'],target=obj['id'],target_type=obj['type'],
                shared=bool(obj.get('shared')),
                label=f"突击敌军{role}{obj['type']} #{obj['id']} {obj['cell']}，血量{obj['hp']}，{origin}。")
        cards['B']=raid(aim)
        other=[e for e in foes if e['type'] in CORE and distance(e,aim['cell'])>=22]
        if other:
            cards['F']=raid(min(other,key=priority))
        near=min(foes,key=lambda e:distance(e,base))
        if near['id']!=aim['id']:
            cards['D']=dict(mode='strike',cell=near['cell'],target=near['id'],target_type=near['type'],
                label=f"先歼灭最近的敌军{near['type']} #{near['id']} {near['cell']}，保持预备队。")
    origin=center(force)
    points=memory.frontiers(s,origin) if memory else []
    if not points and not s.get('survey'):
        points=[recon(s,step)]
    for letter,point in zip('CG',points):
        cards[letter]=dict(mode='scout',cell=point,
            label=f"派小队侦察{point}，距我军中心{round(math.dist(origin,point))}格，探索未知区域。")
    if memory:
        stale=memory.lost_sites(s['frame'])
        if stale:
            last=stale[0]
            cards['R']=dict(mode='scout',cell=last['cell'],
                label=f"派侦察队复查{last['type']}上次出现地点{last['cell']}，确认是否仍在。")
    cards['E']=dict(mode='hold',cell=center(force),label='就地警戒，保持阵型，暂不向外出击。')
    return cards


def situation(mission,s,cards,previous,memory=None):
    description=mission['briefing'].strip()
    objectives=mission.get('objective_lines') or [line.strip() for line in description.splitlines() if '任务目标' in line]
    if not description:
        raise ValueError('missing mission briefing')
    def types(items):
        return dict(Counter(o['type'] for o in items))
    facts=dict(席位=s['seat'],战斗部队=types(troops(s)),部队中心=center(troops(s)) if troops(s) else None,友军战斗单位=types(
        [o for o in by_side(s,1) if o['type'] in ASSAULT]),可见敌军=types(targets(s)),
        五角大楼={o['type']:[o['hp'],o['max'],o['cell']] for o in landmarks(s)},
        剩余计时=s.get('timer'),资金=s['money'],上一方案=previous,本局记忆=memory,
        已知基地=[[o['type'],o['cell'],o['hp'],'共享' if o.get('shared') else '自见']
                  for o in targets(s) if o['type'] in CORE][:10])
    if mission.get('skirmish'):
        facts.update(己方基地=types(base_assets(s)),供电=s.get('power'),
                     生产进度={k:v.get('type') for k,v in s.get('factories',{}).items()})
    return (f"任务：{mission['name']}\n简报：{description}\n任务要求：{'；'.join(objectives) or description}\n"
            +json.dumps(facts,ensure_ascii=False,separators=(',',':'))+'\n'
            +'\n'.join(f'{k}. {v["label"]}' for k,v in cards.items())+'\n选择一个字母：')


def applicable(plan,s):
    if plan['mode']=='build':
        return bool(base_assets(s))
    if plan['mode']=='strike':
        return any(e['id']==plan['target'] and e['type']==plan['target_type'] for e in targets(s))
    if plan['mode']=='protect':
        return bool(landmarks(s))
    return True


class Tactics:
    """Tactical orders are constrained by the accepted plan. Only an explicit skirmish build plan can produce units."""
    def __init__(self):
        self.last={}
        self.scouts=[]
        self.scout_routes={}
        self.raid_ids=set()
        self.builder=Defense({})

    def execute(self,plan,s):
        if s.get('locked') or not applicable(plan,s):
            return []
        if plan['mode']=='build':
            return self.builder.decide(s,production_only=True)
        orders=[]
        now=s['frame']
        def issue(team,op,delay,**fields):
            ids=[o['id'] for o in team if now-self.last.get(o['id'],-10000)>=delay][:48]
            if ids and len(orders)<16:
                orders.append(dict(op=op,units=ids,**fields))
                for uid in ids:
                    self.last[uid]=now
        force=troops(s)
        if not force:
            return []
        mode=plan['mode']
        if mode=='hold':
            issue([o for o in force if o.get('moving') and not o.get('target')],'guard',300)
        elif mode=='scout':
            eligible=[o for o in force if not o.get('deployed') and not o.get('target')]
            if not self.scouts:
                chosen=sorted(eligible,key=lambda o:(o['type'] not in ARMOR,distance(o,plan['cell'])))[:2]
                self.scouts=[o['id'] for o in chosen]
            from scout_contact import advance_route
            team=[o for o in force if o['id'] in self.scouts]
            orders.extend(advance_route(s,self.scout_routes,team,plan['cell']))
        elif mode=='strike':
            aim=next(e for e in targets(s) if e['id']==plan['target'])
            # Keep entrenched defenders in place; the native ally can redeploy
            # them immediately and repeated toggles can pin them at home.
            ready=[o for o in force if not o.get('deployed') and (aim['kind']!=2 or o['type'] in AA)]
            size=max(2,len(force)*2//3)
            squad=sorted(ready,key=lambda o:(o['id'] not in self.raid_ids,
                o['type'] not in ARMOR,distance(o,aim['cell'])))[:size]
            self.raid_ids={o['id'] for o in squad}
            mobile=[o for o in squad if not o.get('target')]
            if aim.get('shared'):
                # An ally's sighting provides a location, not a direct target lock.
                issue([o for o in mobile if distance(o,aim['cell'])>3 and
                       (not o.get('moving') or o['id'] not in self.last)],
                      'attack_move',160,cell=aim['cell'])
            else:
                issue(mobile,'attack',125,target=aim['id'])
        elif mode=='protect':
            blocks=landmarks(s)
            weakest=min(blocks,key=lambda o:(o['hp']/max(1,o['max'] or 1),o['id']))
            base=center(blocks)
            foes=sorted(targets(s),key=lambda o:distance(o,base))
            air=[o for o in foes if o['type']=='ZEP' or o['kind']==2]
            available=[o for o in force if not o.get('target')]
            if air and distance(air[0],base)<32:
                issue([u for u in available if u['type'] in AA and distance(u,base)<25 and
                       (not u.get('deployed') or distance(u,air[0]['cell'])<8)],'attack',70,target=air[0]['id'])
            ground=[e for e in foes if e not in air]
            if ground and distance(ground[0],base)<21:
                intercept=[o for o in available if o['type'] in ARMOR and not o.get('deployed')]
                issue(intercept,'attack',65,target=ground[0]['id'])
            # Protect all sides; concentrate armor at the most damaged block.
            ring=[[-7,0],[0,-7],[7,0],[0,7]]
            for i,offset in enumerate(ring):
                goal=[a+b for a,b in zip(base,offset)]
                group=[o for o in available if o['id']%4==i and o['type'] not in ARMOR]
                issue([o for o in group if not o.get('moving') and not o.get('deployed') and
                       distance(o,base)>11],'attack_move',160,cell=goal)
                issue([o for o in group if o['type'] in ('E1','GGI') and not o.get('deployed')
                       and not o.get('moving') and 3<=distance(o,base)<=11],'toggle_deploy',140)
            guard=[o for o in available if o['type'] in ARMOR and not o.get('moving')
                   and distance(o,weakest['cell'])>9]
            if guard:
                issue(guard,'attack_move',140,cell=[weakest['cell'][0]+4,weakest['cell'][1]+2])
        return orders


def request_plan(cfg,prompt,s,cards,replies):
    started=time.monotonic()
    try:
        letter=choose(cfg,prompt,cards)
        result=dict(choice=letter,plan=cards[letter])
    except Exception as exc:
        # Exception messages from HTTP transports can contain header values.
        result=dict(error=type(exc).__name__)
        if getattr(exc,'response',None) is not None:
            result['http']=exc.response.status_code
    replies.put(dict(session=s['session'],observed=s['frame'],options=cards,
                     seconds=round(time.monotonic()-started,2),**result))


def run(wd):
    cfg=config()
    mission=read(wd,'mission')
    skirmish=mission.get('skirmish',False)
    if not mission.get('briefing','').strip():
        raise ValueError('No mission briefing')
    print('任务指挥',cfg['model'],mission['name'],flush=True)
    print('任务要求', ' '.join(mission.get('objective_lines') or [mission['briefing']]),flush=True)
    replies=queue.Queue()
    last_frame=-100
    session=None
    step=0
    due=0
    pending=False
    active=None
    tactics=Tactics()
    last_ack=None
    watched={}
    last_signature=None
    last_plan_at=0
    previous=''
    while not (wd/'closed').exists():
        time.sleep(.05)
        try:
            s=read(wd)
        except (FileNotFoundError,PermissionError,json.JSONDecodeError):
            continue
        frame=s['frame']
        if session!=s['session']:
            session=s['session']
            active=None
            previous=''
            last_frame=-100
            tactics=Tactics()
            watched.clear()
            memory=MissionMemory()
            step=0
            due=0
        if frame<last_frame+8:
            continue
        last_frame=frame
        now=time.monotonic()
        if frame%48==0 or last_ack!=s['ack']:
            record(wd,'timeline',report(s))
            last_ack=s['ack']
        if watched:
            objects={o['id']:o for o in by_side(s,0)}
            for uid,(start,origin) in list(watched.items()):
                unit=objects.get(uid)
                if not unit or frame-start>220:
                    del watched[uid]
                elif distance(unit,origin)>=2:
                    record(wd,'movement',dict(id=uid,start_frame=start,origin=origin,
                                              frame=frame,cell=unit['cell']))
                    del watched[uid]
        memory.observe(s,troops(s),targets(s))
        if s.get('locked'):
            continue
        if active and not applicable(active,s):
            active=None
            due=0
        if not replies.empty():
            response=replies.get()
            pending=False
            plan=response.get('plan')
            accepted=(response['session']==session and plan is not None and applicable(plan,s)
                      and frame>=response['observed'] and
                      (plan['mode']=='protect' or frame-response['observed']<900))
            record(wd,'plans',dict(model=cfg['model'],frame=frame,accepted=accepted,**response))
            due=now+(0 if plan and not accepted else cfg['min_interval_seconds'])
            if accepted:
                if active!=plan:
                    tactics=Tactics()
                active=plan
                memory.accept(plan,frame)
                previous=plan['label']
                last_plan_at=now
                if plan['mode']=='scout':
                    step+=1
                print(f"第 {frame} 帧 · {response['seconds']} 秒 · {previous}",flush=True)
            elif 'error' in response:
                print('本地模型请求失败',response['error'],response.get('http',''),flush=True)
            else:
                print('战况已变化，丢弃过期方案。',flush=True)
        if (wd/'orders.json').exists():
            continue
        if not troops(s) and not (skirmish and base_assets(s)):
            continue
        signature=(bool(troops(s)), bool(targets(s)), tuple(o['id'] for o in targets(s) if o['type'] in CORE),
                   tuple((o['type'],o['hp']//100) for o in landmarks(s)))
        if (not pending and now>=due and
            (not active or signature!=last_signature or now-last_plan_at>=30 or active['mode']=='scout')):
            cards=options(s,step,memory,skirmish)
            summary=memory.summary(s)
            prompt=situation(mission,s,cards,previous,summary)
            record(wd,'decisions',dict(frame=frame,session=session,system=ROLE,prompt=prompt,memory=summary))
            last_signature=signature
            pending=True
            threading.Thread(target=request_plan,args=(cfg,prompt,s,cards,replies),daemon=True).start()
        if active:
            orders=tactics.execute(active,s)
            if orders and not (wd/'closed').exists():
                send(wd,s,orders,'local_model')
                memory.issued(orders)
                origin={o['id']:o['cell'] for o in troops(s)}
                for order in orders:
                    if order['op'] in ('attack','attack_move'):
                        for uid in order['units']:
                            watched[uid]=(frame,origin[uid])


if __name__=='__main__':
    import sys
    sys.stdout.reconfigure(errors='replace')
    run(Path(sys.argv[1]))
