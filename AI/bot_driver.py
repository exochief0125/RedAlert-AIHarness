"""One second-seat writer. Player tasks precede autonomous local decisions."""
import json
from collections import deque
from pathlib import Path
import queue
import sys
import threading
import sqlite3
from teammate_panel import Panel,describe
from dialog_lane import DialogLane
from player_priority import Priority
from super_build import SuperBuild
from mission_intel import is_mcv,YARDS
from perimeter_guard import PerimeterGuard
from start_scout import markers,Search
from super_fire import SuperFire
from air_sortie import AirSortie
from scout_contact import Recon
from counterspy import CounterSpy
from traffic import Traffic
from field_command import FieldCommand
from operation_options import opportunities
from battle_strategy import notes,public_report
from raid_task import multi_engineer
from chat_store import Store
from contextlib import closing
import time
from agent import read,record,send,by_side,report
from commander import config,stream_answer,ENDPOINT
import requests
from bot_prompt import encode
from battle_memory import open_memory
from session_context import Session,update_task,tasks,FINAL,compact_memory,evidence_counts
from team_archive import real_run,DB_ERRORS,country_of
from upgrade_slots import mo_rules
from battle_map import Atlas,Grid
from model_harness import Harness,SYSTEM,TOOLS,decode_turn,TURN_MAX_TOKENS
from bot_rules import OutcomeTracker
from economy import Economy
from mission_memory import MissionMemory
from player_tools import CHANNELS,situation,ready
from production import BotPlayer,title
from squad_micro import SquadMicro,HELP as MICRO_HELP
from strata_turns import StrataTurns
from battle_map import corner_index
from strategy_lane import StrategyLane
from vision_lane import Vision

def check_queue(cfg):
    """Probe the loopback gateway without forwarding any credential."""
    if not cfg.get('check_strata_queue',True):
        return 'disabled'
    try:
        with requests.Session() as client:
            client.trust_env=False
            with client.get(ENDPOINT.removesuffix('/v1')+'/api/serving',
                            allow_redirects=False,timeout=(.25,.4)) as response:
                if response.status_code!=200:
                    return 'unknown'
                payload=response.json()
        if payload.get('pauseServing') is True:
            return 'paused'
        rows=payload.get('requests')
        if not isinstance(rows,list):
            return 'unknown'
        return 'busy' if any(r.get('state') in ('queued','generating')
            and r.get('model')==cfg['model'] for r in rows) else 'idle'
    except (requests.RequestException,ValueError,TypeError,AttributeError):
        return 'unknown'

def opening_deploy(s,own):
    """Use the starting cell only once, never interfere with a relocation."""
    if s['frame']>600 or any(u.get('yard') or u.get('type') in YARDS for u in own):
        return []
    builders=[u for u in own if is_mcv(u) and not u.get('shared') and u.get('hp',0)>0]
    if len(builders)!=1:
        return []
    u=builders[0]
    cap=u.get('deployment') or {}
    if (not cap.get('allowed') or not cap.get('site_ok') or u.get('moving')
            or u.get('destination') or u.get('deployed') or u.get('target')
            or u['id'] in s.get('deploy_pending',())):
        return []
    return [dict(op='deploy',units=[u['id']])]


def annotate_wave(wave,review):
    """Enrich only the just-finished wave. Missing roster members are not confirmed losses."""
    if not wave.lessons or wave.lessons[-1]['frame']!=review['frame']:
        return
    summary=wave.lessons[-1]['summary']
    for key,types in (('确认损失','损失型号'),('确认击毁','击毁型号')):
        if review.get(key,0)>0:
            summary[key+'下限']=review[key]
            if review.get(types):
                summary[types]=dict(review[types])

def ask(cfg,s,packet,replies,wd,wire):
    # A busy probe consumes no inference slot. The next attempt gets a fresh snapshot.
    gate=check_queue(cfg)
    if gate in ('busy','paused'):
        replies.put((s,dict(deferred=gate)))
        return
    start=time.monotonic()
    metrics=dict(queue_check=gate)
    if '_request_gap' in s:
        metrics['request_gap_s']=s['_request_gap']
    turns=cfg.get('_turns')
    session=cfg.get('_memory')
    sid=cfg.get('_chat_sid') or getattr(session,'sid',None)
    if session:
        cfg=dict(cfg,_audit=session.audit,_frame=s['frame'])
    upto=0
    phase='prompt'
    try:
        role=SYSTEM+cfg.get('_micro_help','')
        # Tactics receives cooperation notes, never raw conversation or a
        # request to compose a reply. It has its own acknowledgment cursor.
        notes=[]
        if sid:
            try:
                with closing(Store(wd)) as db:
                    upto=db.latest(sid)
                    notes=db.agreements(sid)
                    if not session:
                        active=[x for x in tasks(db.db,sid) if x[2] not in FINAL]
                        if active:
                            wire=dict(wire,记忆={'本局协作自报':active[:4]})
                if notes:
                    metrics['handoff_ids']=[mid for mid,_,_ in notes]
                    wire=dict(wire,新协作=notes)
                    if wire.get('地图'):
                        if corners:=corner_index(wire['地图'],'，'.join(row[2] for row in notes)):
                            wire['全图角落地标']=corners
            except DB_ERRORS as exc:
                metrics['memory_error']=type(exc).__name__
        if session:
            try:
                mem=session.read(wire,upto,metrics,turns,process_messages=not cfg.get('_chat_sid'))
                if metrics.get('memory_changed'):
                    wire={k:v for k,v in wire.items() if k!='战略参考'}
                if mem:
                    wire=dict(wire,记忆=mem)
                if metrics.get('excluded_runs') and wire.get('长期'):
                    wire=dict(wire,长期=session.legacy(packet))
            except DB_ERRORS as exc:
                wire=dict(wire,长期=[])
                metrics['memory_error']=type(exc).__name__
                if turns:
                    turns.clear()
        vision=cfg.get('_vision')
        hints={'消息':[[mid,'玩家',text] for mid,_,text in notes]}
        media=vision.image(s['frame'],chat=hints,pending=metrics.get('handoff_ids',())) if vision else {}
        if turns:
            # Strata reports no prefix reuse on image requests. Start a fresh
            # observation and keep image data out of subsequent text histories.
            if media:turns.clear()
            prompt,history=turns.prepare(wire,role,metrics)
        else:
            prompt,history=encode(wire),[]
        # Budget the whole message chain. UTF-8 bytes are conservative for local
        # byte-fallback tokenizers; reserve output and template overhead separately.
        limit=int(cfg.get('context_window',262144))-TURN_MAX_TOKENS-2048
        def fits():
            return len(prompt.encode())+len(role.encode())+metrics.get('history_bytes',0)<=limit
        if history and not fits():
            turns.clear()
            prompt,history=turns.prepare(wire,role,metrics)
        while not fits() and '记忆' in wire:
            core=compact_memory(wire['记忆'])
            if core and core!=wire['记忆']:
                wire=dict(wire,记忆=core)
                metrics['compact_memory']=True
            else:
                wire={k:v for k,v in wire.items() if k!='记忆'}
                metrics['trimmed_memory']=True
            if turns:
                turns.clear()
                prompt,history=turns.prepare(wire,role,metrics)
            else:
                prompt=encode(wire)
        if not fits():
            metrics['context_full']=True
            raise ValueError('上下文容量不足')
        prior_chars=sum(len(m['content']) if m['role']=='user' else len(m['content'][-1]['text']) for m in history)
        metrics.update(input_chars=len(prompt)+len(role)+prior_chars,
                       input_bytes=len(prompt.encode())+len(role.encode())+metrics.get('history_bytes',0))
        # Public chat and memories remain in SQLite. Never duplicate them into JSONL.
        metrics.update(evidence_counts(wire))
        if '战略参考' in wire:
            metrics['strategy_version']=wire['战略参考']['版本']
        logged={k:v for k,v in wire.items() if k not in ('记忆','战略参考','新协作')}
        record(wd,'observations',dict(frame=s['frame'],session=s['session'],packet=packet,wire=logged,
                                      tools=list(TOOLS),history_turns=len(history)//2,
                                      update=prompt if history and not sid and not session else None,
                                      handoff_ids=metrics.get('handoff_ids',[])))
        budget=min(cfg['timeout_seconds'],cfg.get('bot_timeout_seconds',26))
        first=min(budget,cfg.get('bot_first_text_seconds',14))
        phase="stream"
        options=dict(cfg,timeout_seconds=budget,first_text_seconds=first,_prior_turns=history)
        try:
            answer=stream_answer(dict(options,**media),prompt,role,TURN_MAX_TOKENS,metrics)
        except requests.HTTPError as err:
            if not media or err.response is None or err.response.status_code not in (400,413,415,422):
                raise
            vision.enabled=False
            metrics['map_rejected']=err.response.status_code
            options.pop('_audit',None)
            answer=stream_answer(options,prompt,role,TURN_MAX_TOKENS,metrics)
        finally:
            if media:vision.feedback(metrics)
        phase='decision'
        decision,actions=decode_turn(answer,metrics)
        if turns:
            if media or metrics.get('json_repairs'):
                turns.clear()  # Never train the next turn on malformed JSON.
            else:
                turns.accept(wire,prompt,answer,metrics)
        decision.pop('necessary_reply',None)  # Older model templates have no chat channel here.
        result=dict(chat_upto=upto,output=decision,goal=decision['goal'],strategy=decision['strategy'],actions=actions,
                    channels={k:len(decision[k]) for k in CHANNELS})
    except Exception as exc:
        if turns:
            turns.failed()
        error='上下文容量不足，请检查 context_window' if metrics.get('context_full') else type(exc).__name__
        if isinstance(exc,json.JSONDecodeError):
            # No message body, model text or credentials in the diagnostic.
            metrics['json_error']=dict(phase=phase,reason=exc.msg,line=exc.lineno,
                                       column=exc.colno,offset=exc.pos,chars=len(exc.doc))
            where={'stream':'接口数据帧','decision':'模型决策','prompt':'输入情报'}[phase]
            error=f'{where} JSON 格式错误（第 {exc.lineno} 行，第 {exc.colno} 列）'
        if metrics.get('finish_reason')=='length':
            error='模型输出超出长度限制'
        result=dict(error=error,chat_upto=upto)
    replies.put((s,dict(input_frame=s['frame'],seconds=round(time.monotonic()-start,2),
                         metrics=metrics,**result)))

def run(wd):
    identity,store,persistent=open_memory(wd)
    try:
        _drive(wd,identity,store,persistent)
    finally:
        store.close()

def seat_country(wd,identity):
    """The ally mailbox omits country_name. Read only this seat's resolved lobby ID."""
    try:
        parts=json.loads(identity)
        if not isinstance(parts,list) or parts[:2]!=['MO336',2] or len(parts)<4:
            return None
        country=country_of(wd,str(parts[3]))
    except (ValueError,TypeError):
        return None
    return mo_rules().get('countries',{}).get(country) if country in {str(i) for i in range(12)} else None


def _drive(wd,identity,store,persistent):
    cfg=config()
    mission=read(wd,'mission')
    local_country=seat_country(wd,identity)
    grid=Grid.read(wd/'spawnmap.ini')
    use_micro=bool(grid and cfg.get('squad_micro'))
    if use_micro:
        cfg=dict(cfg,_micro_help=MICRO_HELP)
    session=None
    replies=queue.Queue()
    busy=False
    due=0
    last=-1
    harness=None
    panel=None
    with_panel=(wd/'teammate.enabled').is_file() or real_run(wd)
    epoch=0
    lane=None
    dialog=None
    print('本地 Harness · Multi2 ·',mission['name'],cfg['model'],
          '跨局记忆' if persistent else '本局独立记忆',flush=True)
    record(wd,'harness',dict(model=cfg['model'],system=SYSTEM+cfg.get('_micro_help',''),tools=list(TOOLS),persistent=persistent,thinking=False))
    while not (wd/'closed').exists() and not (wd/'spawn_result.json').is_file():
        time.sleep(.065)
        try:
            s=read(wd)
        except (OSError,ValueError):
            continue
        frame=s['frame']
        if local_country and s.get('seat')=='ally' and not s.get('country_name'):
            s['country_name']=local_country
        if s['session']!=session or frame<last:
            if lane:
                lane.interrupt(time.monotonic())
            if dialog:
                dialog.close()
                dialog=None
            lane=StrategyLane(cfg,time.monotonic())
            last_strategy_view=0
            objective=()
            epoch+=1
            session=s['session']
            harness=Harness(identity,wd.name,store)
            cfg=dict(cfg,_turns=StrataTurns(),_chat_sid=None,_memory=None)
            if with_panel:
                if panel:
                    panel.close()
                panel=None
                try:
                    sid=f'{session}.{epoch}'
                    panel=Panel(wd,sid)
                    cfg['_chat_sid']=sid
                    if real_run(wd):
                        cfg['_memory']=Session(wd,sid)
                    dialog=DialogLane(panel,cfg,check_queue)
                except DB_ERRORS:
                    print('队友窗口数据不可用，继续游戏。',flush=True)
            due=last_request=0
            context_budget=24576
            last=-1
            waiting=None
            event_no=0
            pending=None
            history=deque(maxlen=12)
            events=deque(maxlen=60)
            memory=MissionMemory()
            atlas=Atlas(grid)
            cfg['_vision']=Vision(cfg,wd) if grid and cfg.get('vision') else None
            player=BotPlayer()
            priority=Priority(grid,multi=multi_engineer(wd))
            super_build=SuperBuild(wd)
            super_fire=SuperFire()
            air=AirSortie()
            recon=Recon()
            last_recon=[]
            field=FieldCommand(grid,mass=True) if super_build.skirmish else None
            watch=field.support.counterspy if field else CounterSpy(grid)
            if field:
                priority.mass=True
                if local_country and real_run(wd):
                    from column_mix import previous_orders
                    field.plan.previous,field.plan.last_style=previous_orders(wd,local_country)
                field.search=Search(markers(wd/'spawnmap.ini',grid))
            perimeter=PerimeterGuard() if field else None
            opened=False
            last_phase=None
            last_objective=None
            last_assembly=None
            last_detached={}
            last_support={}
            traffic=Traffic(grid)
            last_jam_note=-500
            shown_build=''
            shown_priority=''
            micro=SquadMicro(grid) if use_micro else None
            tracker=OutcomeTracker()
            economy=Economy()
            previous={}
            prev_sw={}
            last_trace=-100
            tracked=set()
        now=time.monotonic()
        if dialog:
            # Read the player's own mailbox before text generation or command
            # processing. The model can be busy, offline or still answering.
            try:
                prev_priority=priority.mid
                priority.poll(panel,s)
                if priority.mid!=prev_priority:
                    if lane.enabled:
                        lane.reset_advice(now,'玩家调整任务',clear=True)
                    dialog.notice=None
                    due=0
            except sqlite3.Error:
                pass  # Cursor is advanced only for rows actually processed.
            dialog.poll(now,frame)
            if dialog.wake_tactics:
                due=0
                dialog.wake_tactics=False
            if dialog.unread and lane.stop:
                lane.interrupt(now)
        standing=priority.standing
        if standing.reset:
            # Discard movement plans, including ones submitted before a paused turn.
            player.routes.clear()
            micro=SquadMicro(grid) if use_micro else None
            air=AirSortie()
            recon=Recon()
            standing.reset=False
        priority.publish(s,panel)
        if last==frame:
            priority.publish(last_state,panel)
            # A paused simulation still has a live chat mailbox. Never emit
            # another game order or re-observe the same frame to service it.
            if dialog and now-last_update>.45:
                if lane.stop:
                    lane.tick(now,frame,due,alert=True)
                dialog.offer(now,last_state,chat_packet,harness.plan,public_report(lane.report),
                             busy=(busy and replies.empty()) or bool(lane.stop),combat=False,due=due,paused=True)
                if now-panel.last>=.16:
                    try:
                        panel.view['stamp']=time.time()
                        panel.db.publish(panel.sid,panel.view,[])
                        panel.last=now
                    except sqlite3.Error:
                        pass
            continue
        last=frame
        last_state=s
        last_update=now
        own=by_side(s,0)
        memory.observe(s,own,by_side(s,2))
        if grid:
            atlas.scan(s.get('survey') or {})
        economy.observe(s)
        changes=[]
        for e in s.get('events',[]):
            if e['seq']>event_no:
                changes.append(e)
                event_no=e['seq']
        for u in own:
            prev=previous.get(u['id'])
            if prev:
                for key in ('Rank','deployed'):
                    if u.get(key)!=prev.get(key):
                        changes.append(dict(frame=frame,kind=key,unit=u['id'],value=u.get(key),source='delta'))
        previous={u['id']:u for u in own}
        super_fire.observe(s,priority)
        if not field:
            watch.observe(s)
            if summary:=watch.summary():s['support']={'反间警戒':summary}
        if field:
            field.scouts=recon.members
        for sw in s.get('superweapons',[]):
            if sw['type'] in prev_sw and sw['ready']!=prev_sw[sw['type']]:
                changes.append(dict(frame=frame,kind='super_ready',product=sw['type'],value=sw['ready'],source='delta'))
            prev_sw[sw['type']]=sw['ready']
        s['auto_place']=dict(player.placement.plans.values())
        outcomes=tracker.observe(s,changes)
        traffic.observe(s)
        s['traffic']=traffic.summary()
        if field:
            advisory=(lane.report if lane.enabled and lane.mode=='advisory' and
                      now-lane.review_at<=120 and not priority.active else None)
            s['_capacity_note']=getattr(super_build,'industry',{})
            field.observe(s,priority,advisory)
            if s['support']!=last_support:
                if panel and last_support:
                    for topic,key,label in (('油井','我方','我方油井'),('生化反应炉','在炉','反应炉人数'),
                                            ('驻军','实测驻军','建筑驻军'),('坦克碉堡','已驻车','碉堡驻车')):
                        n=s['support'].get(topic,{}).get(key,0)
                        if n>last_support.get(topic,{}).get(key,0):
                            panel.note('实测',f'{label} {n}')
                last_support=s['support']
                record(wd,'support',dict(frame=frame,state=last_support))
        player.placement.observe(s,outcomes)
        changes.extend(outcomes)
        urgent=harness.sample(s,own,changes)
        for msg in harness.intel.fresh:
            record(wd,'mission_messages',dict(session=session,**msg))
        for e in changes:
            events.append(e)
            record(wd,'events',e)
        if lane.enabled:
            current=tuple(str(x) for x in harness.intel.goals.values())
            if current!=objective:
                if lane.report or lane.stop:
                    lane.reset_advice(time.monotonic(),'任务目标更新')
                objective=current
        if panel:
            try:
                if time.monotonic()-last_strategy_view>=.5 or 'strategy' not in panel.view:
                    panel.view['strategy']=lane.state(time.monotonic())
                    last_strategy_view=time.monotonic()
                panel.tick(s,own,changes,player,harness.plan)
            except (sqlite3.Error,OSError,ValueError,KeyError,TypeError):
                print('窗口状态异常，继续独立指挥。',flush=True)
                panel.close()
                panel=None
                if dialog:
                    dialog.close()
                    dialog=None
                cfg=dict(cfg,_chat_sid=None)
        ack=s.get('ack') or {}
        now=time.monotonic()
        # A lone unit taking chip damage should not starve every review.
        hits=harness.battle.hits
        recent_hit=bool(hits and frame-hits[-1][0]<=48)
        base_alarm=recent_hit and any(frame-t<=48 for t in harness.battle.alerts.values())
        hit_count=len({uid for t,_,uid in reversed(hits) if 0<=frame-t<=48}) if recent_hit else 0
        combat=base_alarm or hit_count>=4
        blocked_review=(lane.review_blocked(now,urgent,base_alarm,hit_count)
                        if field else urgent or combat)
        if (urgent or combat) and waiting is None:
            due=min(due,last_request+cfg.get('emergency',3))
        review=lane.tick(now,frame,due,alert=blocked_review or due==0)
        if review:
            report_body=review.pop('report')
            explanation=review.pop('explanation','')
            if report_body:
                review['advice']=report_body
            if report_body and panel:
                if (dialog and lane.mode=='advisory' and not dialog.unread and
                        report_body['缘由'] in ('任务目标更新','建造厂减少','近期损失较大','发现新敌基地位置')):
                    dialog.notice=report_body['版本']
                    dialog.fair=True  # One tactical turn before another model call.
                try:
                    panel.db.save_strategy(panel.sid,public_report(report_body))
                    if (explanation and lane.mode=='advisory' and dialog and not dialog.notice
                            and not (dialog.unread or dialog.stop or urgent or combat or priority.active)
                            and not (field and field.hold) and not panel.db.unread(panel.sid)):
                        panel.db.complete(panel.sid,0,frame,explanation,parent=0)
                        review['metrics']['explained']=True
                except sqlite3.Error:
                    panel.note('异常','战略报告未写入历史')
            record(wd,'strategy_lane',dict(frame=frame,epoch=epoch,version=lane.version,**review))
        priority.sentries=watch.reserved
        def chat_packet(state=s):
            # Same seat visibility, current orders and receipts. This observation
            # must not advance tactical history, trigger a map image or replan.
            data=json.loads(situation(mission,state,memory,player.groups,history,events,economy))
            if grid:
                data['地图索引']=atlas.snapshot(state)
                if (vision:=cfg.get('_vision')) and vision.view:
                    view=vision.view
                    data['九区侦察']=dict(帧=view['frame'],已探百分比=view['coverage'],已见敌情数量=view['threats'])
            data['实时任务情报']=harness.intel.context(data)
            if state.get('standing_orders'):data['当前玩家指令']=state['standing_orders']
            if recon.members:
                data['侦察行动']=recon.summary(grid)
            if air.active:
                data['战机任务']=air.summary(grid)
            data['本局累计']=harness.battle.actions.summary()
            data['分批待送']=player.outstanding()
            if super_build.status:
                data['超武建设']=super_build.status
            return data

        if dialog:
            if dialog.kind in ('聊天摘要','战略提醒') and (urgent or combat):
                dialog.close()
            dialog.offer(now,s,chat_packet,harness.plan,public_report(lane.report),paused=not own or not ready(s),
                         busy=busy or bool(lane.stop),combat=urgent or combat,due=due)
        if pending and (ack.get('seq')==pending['seq'] or frame-pending['frame']>240):
            receipt=ack if ack.get('seq')==pending['seq'] else dict(error='no confirmation')
            pending['ack']=receipt
            player.acknowledge(pending['orders'],receipt)
            standing.receipt(pending['orders'],receipt,pending['frame'])
            if not field:watch.receipt(pending['orders'],receipt,pending['frame'])
            recon.receipt(pending['orders'],receipt,pending['frame'])
            air.receipt(pending['orders'],receipt,pending['frame'])
            traffic.receipt(pending['orders'],receipt)
            if field:
                field.receipt(pending['orders'],receipt,pending['frame'])
                perimeter.receipt(pending['orders'],receipt,pending['frame'])
            if priority.attack:
                priority.attack.receipt(pending['orders'],receipt,pending['frame'])
            if micro:
                micro.receipt(receipt)
            if lane.enabled:
                lane.intel.receipt(pending['orders'],receipt)
            harness.battle.actions.receive(pending['orders'],receipt)
            if panel:
                panel.receipt(pending)
            record(wd,'receipts',pending)
            for i,status in enumerate(receipt.get('statuses',[])):
                if status=='Ok' and i in pending['scouts'] and pending['orders'][i]['op']=='move':
                    memory.recent.append(pending['orders'][i]['cell'])
                if status!='Ok':
                    player.routes.pop(tuple(pending['orders'][i]['units']),None)
            print('  回执',frame,receipt.get('statuses',receipt.get('error')),flush=True)
            # A queue acknowledgement precedes the actual simulation update.
            # Use the next published state before quoting cash or dispatching more.
            wait_for_factory=(frame==receipt.get('frame') and any(
                a['op'] in ('queue','cancel','pause') and status=='Ok'
                for a,status in zip(pending['orders'],receipt.get('statuses',[]))))
            pending=None
            if wait_for_factory and 'commitments' in s:
                continue
        if frame-last_trace>=48:
            record(wd,'movement',dict(frame=frame,bot=s.get('bot'),owned=report(s)['owned'],
                posts=[[u['id'],u['bunker_occupant'],u.get('bunker_open')] for u in own if 'bunker_occupant' in u],
                explored=len((s.get('survey') or {}).get('explored',[])),
                units=[[u['id'],u['type'],u['cell'],u['hp'],u['moving'],u['target']]
                       for u in own if u['kind']!=3 or u['id'] in tracked]))
            last_trace=frame
        if micro and not ready(s):
            micro=SquadMicro(grid)
        if not ready(s):
            recon=Recon()
            air=AirSortie()
        if not ready(s) or pending or (wd/'orders.json').exists():
            continue
        orders,errors,scouts=[],[],[]
        source='local_model'
        accepted_plan=None
        urgent_orders=priority.advance(s,player)
        manual=bool(standing.issued)
        autonomous=not standing.hold and not manual
        authorized=[a for a in urgent_orders if a['op'] in ('move','land','deploy','undeploy','stop')]
        if field and not manual:
            urgent_orders.extend(field.recall_orders(s,priority,urgent_orders))
            if field.mass:
                urgent_orders=field.wave.protect(urgent_orders)
            field.plan.adopt(player,priority.locked)
        s['_model_ready']=not replies.empty()
        s['_player_active']=bool(priority.active or priority.locked or (dialog and dialog.unread))
        build_orders=[]
        if (field and not opened and not urgent_orders and not s['_player_active']
                and not s['_model_ready'] and not priority.mid):
            build_orders=opening_deploy(s,own)
            if build_orders:
                opened=True
                super_build.status='开局基地车原地展开'
        if not urgent_orders and not build_orders:
            build_orders=super_build.advance(s,player,priority.locked)
        if field:
            s['_capacity_note']=getattr(super_build,'industry',{})
        if not urgent_orders and shown_build!=super_build.status:
            shown_build=super_build.status
            record(wd,'super_build',dict(frame=frame,status=shown_build,orders=build_orders,
                   money=s.get('money'),power=s.get('power')))
            if panel and shown_build:
                panel.note('建设',shown_build)
        priority.publish(s,panel)
        if shown_priority!=priority.status:
            shown_priority=priority.status
            record(wd,'player_priority',dict(frame=frame,mid=priority.mid,status=priority.status,
                   active=priority.active,locked=sorted(priority.locked),
                   assault=priority.attack.tally if priority.attack else None))
        try:
            if urgent_orders or build_orders:
                # Keep the model result in the mailbox until after the receipt.
                raise queue.Empty
            old,result=replies.get_nowait()
        except queue.Empty:
            orders=urgent_orders or build_orders or player.advance(s)
            if urgent_orders:
                source='player_priority'
                goal=priority.status
            elif build_orders:
                source='super_build'
                goal=super_build.status
            elif any(a['op']=='cancel' for a in orders):
                source='upgrade_recovery'
                goal='取消无可用升级槽的组件，释放产线'
                if panel:
                    panel.note('纠错',goal)
            elif any(a['op']=='place' for a in orders):
                source='auto_place'
                goal='自动选址放置'
            elif any(a['op']=='queue' for a in orders):
                source='production_batch'
                goal='续送已选批次'
            else:
                source='patrol'
                goal='继续巡逻'
        else:
            busy=False
            if old['session']!=session or old['_epoch']!=epoch:
                continue
            if old.get('_order_version',0)!=standing.version:
                due=0
                continue
            if 'deferred' in result:
                if panel:
                    panel.status('本地模型忙，持续观察')
                if waiting is None:
                    waiting=time.monotonic()
                    record(wd,'queue',dict(frame=frame,state=result['deferred']))
                    print(f'[{frame}] 本机接口忙，继续观察，空闲后使用最新战况。',flush=True)
                due=time.monotonic()+.8
                continue
            metrics=result['metrics']
            if waiting is not None:
                wait=round(max(0,time.monotonic()-waiting-result['seconds']),2)
                metrics['deferred_s']=wait
                record(wd,'queue',dict(frame=old['frame'],state='resumed',deferred_s=wait))
                print(f"接口已恢复，等待约 {wait}s，采用第 {old['frame']} 帧战况。",flush=True)
                waiting=None
            lane.tactical_health(metrics,result.get('seconds'))
            if metrics.get('memory_changed'):
                lane.reset_advice(time.monotonic(),'队友偏好或往局范围更新',clear=True)
            first=metrics.get('first_text_s')
            if first is not None and first>7:
                context_budget=max(12288,context_budget-4096)
            elif first is not None and first<4:
                context_budget=min(24576,context_budget+2048)
            goal=result.get('goal','')
            held=[]
            actions=[]
            if 'error' in result:
                print('模型请求或指令格式错误',result['error'],'，稍后重试',flush=True)
                errors=[result['error']]
            else:
                try:
                    actions,held=priority.protect(old,s,player,result['actions'],super_build.locked)
                    if field and 0<=frame-old['frame']<900:
                        actions=super_build.steer(s,actions)
                        actions=field.plan.steer(s,player,actions,field.protected)
                    orders,errors,scouts=player.compile(old,s,actions)
                    if field:
                        if old.get('forces',{}).get('协同机会'):
                            field.operation_context(s,priority,player)
                        orders,scouts=field.screen(s,orders,scouts,player,old,errors)
                    orders,scouts=super_fire.prefer(orders,scouts)
                    errors.extend(held)
                    if held:
                        goal=priority.status or super_build.status
                    if not held and old.get('_priority_revision',0)==priority.revision and (orders or not errors):
                        accepted_plan=result
                except ValueError as exc:
                    errors=[str(exc)]
                first=metrics.get('first_text_s','?')
                counts=result.get('channels',{})
                plan=' '.join(f'{label}{counts[key]}' for key,label in
                              zip(CHANNELS,('调兵','生产','基地')))
                direction=(result.get('strategy') if accepted_plan else None) or harness.plan
                cache=f"缓存{metrics.get('cached_tokens','?')}/{metrics.get('input_tokens','?')} 新读{metrics.get('fresh_tokens','?')}"
                print(f"[{frame}] {cache} 战略 {direction} 请求 {result['seconds']}s，首字 {first}s {plan} {goal}",orders,errors,flush=True)
            if lane.enabled:
                if lane.report and metrics.get('strategy_version')==lane.version:
                    lane.published+=1
                    lane.accepted+=int(accepted_plan is not None)
                lane.intel.record(frame,result,errors)
                if accepted_plan and result.get('output',{}).get('task'):
                    lane.intel.reason='协作分工变化'
                    lane.next=min(lane.next,time.monotonic()+8)
            if panel:
                # Never display a rejected tank batch as the active plan.
                visible=result
                if held or field:
                    kept=[a for a in actions if isinstance(a,dict) and a.get('op')=='queue' and isinstance(a.get('product'),str)
                          and (not field or field.plan.lanes.get(a.get('product')) not in ('Building','Defense'))]
                    visible=dict(result,goal=goal,output={'production':kept})
                panel.decision(visible,errors)
                if accepted_plan and 0<=frame-old['frame']<900:
                    try:
                        if result['output'].get('task'):
                            update_task(panel.db.db,panel.sid,result,frame)
                        if mids:=metrics.get('handoff_ids'):
                            panel.db.applied(panel.sid,mids,frame)
                    except sqlite3.Error:
                        panel.note('异常','本轮协作状态未保存')
            record(wd,'decisions',dict(frame=frame,session=session,rejected=errors,**result))
            # A deliberate idle turn should not displace prior action evidence or
            # amplify previous idle wording in the next prompt.
            if not orders and errors:
                history.append(dict(frame=frame,errors=errors))
        # Split mixed orders before infantry and ground recon take ownership
        # of their command indexes. Pilot updates need no new model response.
        if field and field.mass and not manual:
            orders=field.wave.protect(orders,scouts)
        original=bool(orders)
        if autonomous:
            air.drive(s,orders,scouts,priority,field,player,source=='player_priority')
        if not original and orders:
            source='air_sortie'
            goal='战机锁定、侦察与返航'
        if micro and priority.attack and not priority.attack.done:
            # Explicit all-army orders must not be turned into short marches
            # or displaced by an older squad's next waypoint.
            if micro.plans:
                micro=SquadMicro(grid)
        elif micro and autonomous:
            original=bool(orders)
            orders,scouts=micro.batch(s,orders,scouts,player.routes)
            if orders and not original:
                source='squad_micro'
                goal='步兵协同推进'
        if field and not manual:
            extra=field.advance(s,priority,player,micro,memory,orders,scouts)
            if field.mass:
                for review in field.wave.reviews(s,changes):
                    annotate_wave(field.wave,review)
                    record(wd,'wave_reviews',review)
                if panel and field.wave.pending_launch:
                    panel.note('总攻',f'第{field.wave.serial}波 · 200人 · 锁定攻移 {field.wave.target["cell"]} · 不撤退')
                if panel and not field.wave.pending_launch:
                    wave=field.wave
                    step=(wave.serial,wave.gathered//50,wave.waiting if wave.gathered>=200 else '')
                    if step!=last_assembly and (wave.gathered>=50 or last_assembly is None):
                        last_assembly=step
                        panel.note('集结',f'第{wave.serial+1}波 · 到位 {wave.gathered}/200 · {wave.waiting}')
            elif review:=harness.battle.wave(s,field.wave,changes):
                annotate_wave(field.wave,review)
                record(wd,'wave_reviews',review)
            if field.support.issued:
                record(wd,'support',dict(frame=frame,orders=field.support.issued,state=s['support']))
            phase=field.wave.phase
            wave_target=field.wave.target if phase and not field.wave.reason else None
            detail_plan=field.wave.summary()
            sector=detail_plan.get('作战区')
            target_id=(sector[0],detail_plan.get('战法')) if sector else (wave_target or {}).get('id')
            wave_changed=phase!=last_phase or target_id!=last_objective
            detached={k:s['forces'][k] for k in ('分矿进度','特遣分队') if k in s['forces']}
            if extra or detached!=last_detached or wave_changed and (phase or last_phase):
                record(wd,'combined_arms',dict(frame=frame,plan=s['forces'],orders=extra,
                                               members=sorted(field.wave.members)))
            if panel and detached!=last_detached:
                task=detached.get('特遣分队',{})
                if task.get('阶段') and task!=last_detached.get('特遣分队'):
                    panel.note('特遣',f"{task['任务']} · {task['阶段']} · {task['目标']}")
                post=detached.get('分矿进度')
                if post and post!=last_detached.get('分矿进度'):
                    panel.note('分矿',post['进展'] if isinstance(post,dict) else post)
            last_detached=detached
            if extra:
                if not orders:
                    source='combined_arms'
                    goal='据点驻防与后勤' if field.support.issued else '混编补给、侦察和成队推进'
                orders=orders+extra
            if panel and phase and wave_changed and not field.mass:
                mix=detail_plan.get('分工',{})
                detail=' '.join(f'{k}{n}' for k,n in mix.items())
                goal_name=(sector[0]+' · '+detail_plan['战法'] if sector and wave_target else
                           (title(wave_target['type']) or wave_target['type']) if wave_target else field.wave.reason)
                panel.note('主力',f'{phase} · {len(field.wave.members)}人 · {goal_name} · {detail}')
            last_phase,last_objective=phase,target_id
            if autonomous and not urgent_orders and not s['_player_active']:
                patch=perimeter.advance(s,player,priority.locked,orders)
                if patch:
                    if not orders:
                        source='perimeter_guard'
                        goal=perimeter.status
                    orders=orders+patch
                    record(wd,'perimeter_guard',dict(frame=frame,status=perimeter.status,orders=patch))
        if not field and autonomous and not urgent_orders and not s['_player_active'] and watch.sites:
            # Co-op has no skirmish planner. Share its watch only with a productive base.
            blocked=priority.locked|({'Infantry'} if player.tail.get('Infantry') else set())
            crew=priority.reserved|standing.reserved|set(recon.members)
            for group in player.routes:crew.update(group)
            patch=watch.advance(s,protected=crew,blocked=blocked,orders=orders)
            if patch:
                if not orders:source,goal='counterspy','反间警戒'
                orders=orders+patch
                priority.sentries=watch.reserved
        # Reassess both model and automatic scouts even while inference is busy.
        before=len(orders)
        if autonomous:
            recon.drive(s,orders,scouts,priority,player,field,micro)
        if not before and orders:
            source='recon'
            goal='侦察接敌与脱离'
        if (activity:=recon.summary())!=last_recon:
            record(wd,'recon',dict(frame=frame,activity=activity))
            last_recon=activity
        if field:
            field.scouts=recon.members
        # Use only remaining slots and never change order indexes, scout
        # receipts, squad pending keys, or the priority controller's roster.
        protected=set(recon.members)|standing.reserved|watch.reserved
        if field:
            protected.update(field.protected)
        relief=traffic.assist(s,orders,priority,player,micro,protected) if autonomous else []
        if relief:
            if not orders:
                source='traffic'
                goal='自动疏通出兵口和受阻路段'
            orders=orders+relief
        # Recheck friendly paths after movement, reservations and traffic.
        # Append without shifting unit receipts, even while inference is busy.
        if field and field.mass and not manual:
            orders=field.wave.protect(orders,scouts,(recon,micro))
        fire=super_fire.advance(s,priority,field,orders) if autonomous else None
        if fire:
            if not orders:
                source='super_fire'
                goal=super_fire.status
            orders=orders+[fire]
        orders,scouts=standing.final(orders,scouts,authorized,controllers=(recon,micro))
        if orders:
            try:
                # Poll a human message arriving during pathfinding before dispatch.
                # A late AI reply alone must not interrupt a player's movement.
                if dialog and any(row[1]=='玩家' for row in panel.db.rows(panel.sid,priority.cursor)):
                    raise InterruptedError('player message pending')
                seq=send(wd,s,orders,source)
            except (sqlite3.Error,OSError) as exc:
                standing.receipt(orders,{},frame)
                if not field:watch.receipt(orders,{},frame)
                if priority.attack:
                    priority.attack.receipt(orders,{},frame)
                traffic.receipt(relief,{})
                if field:
                    field.receipt(orders,{},frame)
                recon.receipt(orders,{},frame)
                air.receipt(orders,{},frame)
                record(wd,'decisions',dict(frame=frame,error=type(exc).__name__))
                continue
            if fire:
                super_fire.sent(frame,fire)
                record(wd,'super_fire',dict(frame=frame,seq=seq,order=fire,
                       ready_frame=super_fire.since[fire['product'].lower()]))
                if panel:
                    panel.note('超武',super_fire.status)
            if relief:
                s['traffic']=traffic.summary()
                record(wd,'traffic',dict(frame=frame,seq=seq,summary=s['traffic'],orders=relief))
                if panel and frame-last_jam_note>=240:
                    count=sum(len(a['units']) for a in relief if a['op']=='move')
                    panel.note('疏导',f'正在给{count}个单位分配去路' if count else '恢复被堵部队的原路线')
                    last_jam_note=frame
            if panel:
                panel.note('发送',describe(orders))
            if source not in ('player_priority','super_build','traffic','combined_arms','super_fire','recon','air_sortie','perimeter_guard','counterspy'):
                player.submitted()
            tracker.issued(s,seq,orders)
            tracked.update(i for a in orders for i in a['units'])
            pending=dict(frame=frame,seq=seq,goal=goal,orders=orders,scouts=scouts,rejected=errors)
            if source=='local_model' and result.get('metrics',{}).get('strategy_version'):
                pending['strategy_version']=result['metrics']['strategy_version']
            history.append(pending)
        if accepted_plan is not None:
            before=harness.plan
            harness.commit_plan({'帧':old['frame']},accepted_plan)
            if harness.plan!=before:
                record(wd,'strategy',dict(session=session,frame=frame,source_frame=old['frame'],
                                          strategy=harness.plan))
        # An invalid tactical order is also a reason to review. Build the
        # strategic request from a fresh observation instead of the old plan.
        if (lane.enabled and not lane.stop and not busy and not waiting and own
                and not (dialog and (dialog.unread or dialog.stop))
                and time.monotonic()>=lane.next and due>0 and not blocked_review):
            if field:
                field.publish(s,priority)
                review_packet=chat_packet()
                review_packet['_priority_active']=priority.active
                if priority.status:
                    review_packet['玩家优先任务']=priority.status
                review_packet['_battle_options']=notes(s,field,priority.book,grid)
                lane.offer(cfg,review_packet,harness.plan,time.monotonic(),due,
                           state=s,recent=list(memory.recent)[-6:]+list(air.visited))
            elif accepted_plan is not None and not accepted_plan['metrics'].get('memory_error'):
                lane.offer(cfg,packet,harness.plan,time.monotonic(),due)
        if dialog and dialog.unread and not busy and not lane.stop:
            dialog.offer(time.monotonic(),s,chat_packet,harness.plan,public_report(lane.report),
                         busy=False,combat=urgent or combat,due=due)
        if (not orders or source in ('traffic','combined_arms','super_fire','recon','air_sortie','perimeter_guard')) and not busy and own and time.monotonic()>=lane.tactical_due(due):
            if (dialog and dialog.stop) or lane.yielding(time.monotonic()):
                continue
            packet=json.loads(situation(mission,s,memory,player.groups,history,events,economy))
            if priority.status:
                packet['玩家优先任务']=priority.status
            if super_build.status:
                packet['超武建设']=super_build.status
            if grid:
                packet['地图索引']=s['_map']=atlas.snapshot(s)
                packet['实时任务情报']=harness.intel.context(packet)
                if vision:=cfg.get('_vision'):
                    vision.capture(s,packet,recent=list(memory.recent)[-6:]+list(air.visited))
            if field and not priority.active and not field.hold:
                field.operation_context(s,priority,player)
                if choices:=opportunities(s):
                    s['forces']['协同机会']=choices
                    packet.setdefault('混编与出击',{})['协同机会']=choices
            if totals:=harness.battle.actions.summary():
                packet['本局累计']=totals
            if outstanding:=player.outstanding():
                packet['分批待送']=outstanding
            # SQLite and the mutable memory stay on the observer thread; only a
            # frozen snapshot goes to the local HTTP worker.
            try:
                wire=harness.context(packet,byte_limit=context_budget)
                if activity:
                    wire['侦察行动']=recon.summary(grid)
                if air.active:
                    wire['战机任务']=air.summary(grid)
                if priority.status:
                    wire['玩家优先任务']=priority.status
                if standing.context():wire['当前玩家指令']=standing.context()
                if super_build.status:
                    wire['超武建设']=super_build.status
                if super_fire.status and not standing.hold:
                    wire['超武协同']=super_fire.status+'。主超武自动选安全目标，侦察与开关技能由你决定。'
                if micro:
                    groups=micro.summary()
                    wire['即时']['步兵协同']=groups
                    if groups:
                        packet['步兵协同']=[{k:t[k] for k in ('阶段','到点','在队','目标')} for t in groups[:3]]
                if lane.enabled:
                    lane.observe(s,packet,wire,time.monotonic())
                    lane.attach(wire)
            except ValueError as exc:
                record(wd,'decisions',dict(frame=frame,error=str(exc)))
                due=time.monotonic()+max(1,cfg['min_interval_seconds'])
                continue
            if harness.memory_error:
                record(wd,'memory',dict(frame=frame,error='长期记忆读取失败，继续本局'))
                harness.memory_error=False
            if panel:
                panel.status('正在决策')
            busy=True
            if dialog:
                dialog.fair=False
            previous_request=last_request
            last_request=time.monotonic()
            due=last_request+max(1,cfg['min_interval_seconds'])
            old=dict(s,_epoch=epoch)
            if previous_request:
                old['_request_gap']=round(last_request-previous_request,3)
            threading.Thread(target=ask,args=(cfg,old,packet,replies,wd,wire),daemon=True).start()
    if dialog:
        dialog.close()
    if lane:
        lane.interrupt(time.monotonic())
    if panel:
        panel.close()
    if harness is not None:
        archived=persistent and harness.archive(wd)
        record(wd,'memory',dict(session=session,frame=last,archived=archived,
                                observed=harness.battle.stats.outcomes))

if __name__=='__main__':
    run(Path(sys.argv[1]))
