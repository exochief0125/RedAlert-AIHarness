"""Session projection for the Python seat. No decision or additional inference here."""
import json,re,sqlite3,zlib
from contextlib import closing
from battle_memory import Experience,scope
from team_archive import Library,identity,country_of,DB_ERRORS,preference
from chat_store import Store
from bot_prompt import encode

HISTORY=re.compile(r'上上?[一场把局次回盘]|之前.{0,8}(局|玩|说过|打过)|以前|昨天|历史|往局|战绩|胜率|复盘|还记得|几局|前几|上回|上周')
FINAL=('完成','撤销','替代')

def compact_memory(memory):
    """Keep commitments and one grounded example if the normal projection won't fit."""
    core={k:memory[k] for k in ('偏好变更','本局协作自报','协作备忘','玩家长期偏好') if memory.get(k)}
    if lessons:=memory.get('往局经验'):
        core['往局经验']=lessons[:1]
    return core

def evidence_counts(data):
    """Only counts go to timing logs. The full request belongs in the private journal."""
    memory=data.get('记忆',data)
    live=data.get('即时',data.get('战况',data))
    forces=live.get('混编与出击',live)
    return dict(past_lessons=len(memory.get('往局经验',())),
                setback_areas=len(data.get('本局攻势受挫') or forces.get('本局攻势受挫',())))

def update_task(db,sid,turn,frame):
    """Model-reported intent only. It never confirms delivery, updates a preference or orders a unit."""
    task=turn.get('output',{}).get('task')
    if not isinstance(task,dict):
        return
    mid,state,goal=task.get('source'),task.get('state'),task.get('goal')
    if (type(mid)!=int or mid<=0 or mid>turn.get('chat_upto',0) or state not in ('进行','受阻',*FINAL)
        or not isinstance(goal,str) or not 1<=len(goal.strip())<=50):
        return
    if not db.execute("SELECT 1 FROM messages WHERE sid=? AND id=? AND role='玩家'",(sid,mid)).fetchone():
        return
    last=db.execute("SELECT state,goal FROM tasks WHERE sid=? AND mid=? ORDER BY frame DESC LIMIT 1",
                    (sid,mid)).fetchone()
    if last and (last[0] in FINAL or (last[0],last[1])==(state,goal)):
        return
    if not last and mid not in turn['metrics'].get('handoff_ids',turn['metrics'].get('chat_pending',[])):
        return
    with db:
        db.execute('INSERT OR IGNORE INTO tasks VALUES(?,?,?,?,?)',(sid,mid,frame,state,goal.strip()))

def tasks(db,sid):
    return db.execute("""SELECT t.mid,t.frame,t.state,t.goal FROM tasks t JOIN
       (SELECT mid,max(frame) AS last FROM tasks WHERE sid=? GROUP BY mid) u
       ON t.mid=u.mid AND t.frame=u.last WHERE t.sid=? ORDER BY t.frame DESC""",(sid,sid)).fetchall()

def journal(db,sid,body,frame,kind):
    # Whitelist request fields. Do not capture headers, URL, key path or adapter config.
    safe={k:body[k] for k in ('model','messages','temperature','max_tokens','stream','stream_options',
          'chat_template_kwargs','reasoning_effort') if k in body}
    blob=zlib.compress(encode(safe).encode(),2)
    with db:
        return db.execute('INSERT INTO requests(sid,frame,kind,body) VALUES(?,?,?,?)',
                           (sid,frame,kind,blob)).lastrowid

def inspect(db,sid,offset=0):
    row=db.execute('SELECT frame,kind,body FROM requests WHERE sid=? ORDER BY id DESC LIMIT 1 OFFSET ?',
                   (sid,offset)).fetchone()
    if row:
        return row[0],row[1],json.loads(zlib.decompress(row[2]))

class Session:
    def __init__(self,wd,sid):
        self.wd,self.sid=wd,sid
        self.root=wd.parent.parent
        self.mapkey,self.country=identity(wd)
        self.indexed=False
        self.revision=None
        self.strategic={}
        self.after=0
        self.excluded=set()
        self.bases=None
        self.recent=[]

    def audit(self,frame,kind,body):
        try:
            with closing(sqlite3.connect(self.wd/'chat.sqlite3',timeout=.15)) as db:
                journal(db,self.sid,body,frame,kind)
        except DB_ERRORS:
            return False
        return True

    def legacy(self,packet):
        path=self.root/'bot-memory.sqlite3'
        if not path.is_file():
            return []
        with closing(Experience(path)) as store:
            return store.recall(scope(self.wd),self.wd.name,
                {**packet.get('经济',{}),**packet.get('并行反馈',{})},self.excluded)

    def read(self,wire,upto,metrics,turns,*,dialog=False,process_messages=True):
        # Only the inference worker reads history. Each connection belongs to this thread.
        with closing(Library(self.root)) as lib,closing(Store(self.wd)) as store:
            if not self.indexed:
                lib.backfill()
                self.indexed=True
            if store.panel()[0]!=self.sid:
                return {}
            self.country=country_of(self.wd,self.country)
            result={}
            db=store.db
            statuses=[]
            # A chat retry must see the outcome of the original preference
            # update. Library.change is idempotent by session and message id.
            pending=set(metrics.get('chat_pending',[]))
            after=min(self.after,min(pending)-1) if dialog and pending else self.after
            for mid,role,body,*_ in (store.rows(self.sid,after,upto) if process_messages else ()):
                if role=='玩家' and (cmd:=preference(body)):
                    status=lib.change(*cmd,source=f'{self.wd.name}/{self.sid}/{mid}')
                    statuses.append([mid,status,cmd[0]])
                self.after=mid
            if statuses:
                result['偏好变更']=statuses[-3:]
            notes=lib.notes()
            rev=([r['id'] for r in notes],tuple(r[0] for r in lib.db.execute('SELECT run FROM hidden ORDER BY run')))
            if not dialog:
                self.excluded=set(rev[1])
            if rev[1]:
                metrics['excluded_runs']=len(rev[1])
            if not dialog and self.revision is not None and rev!=self.revision:
                metrics['memory_changed']=True
                if turns:
                    turns.clear()
            if not dialog:
                self.revision=rev
            question=' '.join(row[0] for mid in sorted(pending) if mid<=upto
                for row in db.execute("SELECT body FROM messages WHERE sid=? AND id=? AND role='玩家'",(self.sid,mid)))
            if notes:
                notes.sort(key=lambda n:n['slot'] in question,reverse=True)
                result['玩家长期偏好']={n['slot']:n['body'] for n in notes[:8]}
            if career:=lib.career(self.country,self.wd.name.split('-')[0],wd=self.wd):
                result['同阵营战绩']=career
            if exp:=lib.experience(self.mapkey,self.country,self.wd.name.split('-')[0],wd=self.wd):
                result['同条件经验']=exp
            if examples:=lib.experience(self.wd,wire):
                result['往局经验']=examples
            if lessons:=lib.lessons(self.mapkey,self.country,self.wd,wire):
                result['可比往局']=lessons
            if HISTORY.search(question) and not re.search('本局|这局|这盘',question):
                result['历史查询']=lib.recall(question,wd=self.wd)
            # Retrieve only the part that was compacted out. No duplicate current messages.
            before=metrics.get('chat_summary',0)
            if before and '历史查询' not in result and re.search('刚才|之前|说过|还记得|这局|本局|查历史',question):
                terms=re.findall('基地车|分基地|矿车|防守|经济|支援|油井|左下角|科技|矿区',question)
                term=next(iter(re.findall(r'[“「"](.{1,40}?)[”」"]',question)),next(iter(terms),''))
                hits=db.execute("""SELECT id,body FROM messages WHERE sid=? AND role='玩家'
                    AND id<=? AND instr(body,?)>0 ORDER BY id DESC LIMIT 3""",(self.sid,before,term)).fetchall()
                if hits:
                    result['本局摘要前原话']=[[i,b[:160]] for i,b in hits]
            f=wire['即时']['帧']
            states=tasks(db,self.sid)
            active=[list(r) for r in states if r[2] not in FINAL and 0<=f-r[1]]
            closed=[list(r) for r in states if r[2] in FINAL and 0<=f-r[1]<5400]
            if active or closed:
                result['本局协作自报']=active[:4]+closed[:3]
            # Hide stale agreements once the corresponding task is closed.
            done={r[0] for r in states if r[2] in FINAL}
            recent=[[mid,t,body] for mid,t,body in db.execute(
                "SELECT mid,frame,body FROM handoffs WHERE sid=? AND frame<=? ORDER BY mid DESC LIMIT 4",
                (self.sid,f)) if mid not in done]
            if recent:
                result['协作备忘']=recent[::-1]
            if dialog:
                # Chat must not reset tactical map deltas, history or cache revision.
                if self.recent:
                    result['本局基地变化']=self.recent.copy()
                return result
            self.strategic={k:result[k] for k in ('玩家长期偏好','同条件经验','往局经验','可比往局') if k in result}
            if active:
                self.strategic['本局协作自报']=[[r[1],r[2],r[3]] for r in active[:3]]
            if recent:
                self.strategic['协作备忘']=[[t,b[:100]] for _,t,b in recent[:2]][::-1]
            board=wire.get('地图',{}).get('地标',{})
            bases={k:v[0] for k,v in board.items() if k.startswith('BASE')}
            if self.bases is None:
                old=db.execute('SELECT body FROM memory_view WHERE sid=? AND frame<=?',(self.sid,f)).fetchone()
                if old:
                    snapshot=json.loads(old[0])
                    self.bases=snapshot.get('基地')
                    self.recent=snapshot.get('本轮记忆',{}).get('本局基地变化',[])
            if self.bases is not None:
                for k in bases.keys()-self.bases.keys():
                    self.recent.append([f,k,bases[k],'新观测到建造厂'])
                for k in self.bases.keys()-bases.keys():
                    self.recent.append([f,k,self.bases[k],'不再在场，原因未确认'])
            self.bases=bases
            self.recent=self.recent[-5:]
            if self.recent:
                result['本局基地变化']=self.recent.copy()
            if stats:=wire.get('战场',{}).get('本局累计'):
                metrics['accepted_orders']=sum(stats.get('排产受理件数',{}).values())
            metrics['long_notes']=len(notes)
            metrics['past_games']=sum(lib.stats().values())
            # Preserve a small independent projection for the companion window.
            # The model already sees these in 即时. Also show them beside past games in the panel.
            forces=wire['即时'].get('混编与出击',{})
            view={k:forces[k] for k in ('上波结果','本局攻势受挫') if forces.get(k)}
            snapshot=dict(基地=bases,本轮记忆={**view,**result},本局累计=wire.get('战场',{}).get('本局累计',{}),
                          经济=wire['即时'].get('经济',{}),余款=wire['即时'].get('发展优先',{}).get('扣已知余款后资金'))
            with db:
                db.execute('INSERT OR REPLACE INTO memory_view VALUES(?,?,?)',(self.sid,f,encode(snapshot)))
            return result
