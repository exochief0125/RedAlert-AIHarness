"""Bounded, match-private chat continuations. The full logical wire stays replayable."""
from bot_prompt import encode
from battle_map import corner_index

# Hard bound on a single context segment, never on game duration or decisions.
MAX_TURNS=8
MAX_BYTES=49152
# A new observation replaces everything except explicitly named, identical fields.
STABLE=('地形字段','己方建筑','代号对应名称','中立建筑','附近地形','矿点')
MEMORY=('任务','长期','战略','战场','实时任务情报')

def update(previous,wire):
    out=dict(wire)
    live=out['即时']=dict(wire['即时'])
    keep=[k for k in MEMORY if k in out and previous.get(k)==out[k]]
    same=[k for k in STABLE if k in live and previous['即时'].get(k)==live[k]]
    for k in keep:
        del out[k]
    for k in same:
        del live[k]
    return dict(沿用上轮=keep,即时沿用=same,**out)

def with_chat(data,chat,pending=(),fresh=None):
    """Chat stays chronological. Only a newly delivered location gets a map hint."""
    if not chat:
        return data
    out={}
    if fresh is None:
        out['队内会话']=chat
    elif fresh:
        out['队内新增']=fresh
    if pending and data.get('地图'):
        for i,speaker,body in reversed(chat['消息']):
            if speaker=='玩家' and i in pending:
                if corners:=corner_index(data['地图'],body):
                    out['全图角落地标']=corners
                break
    return {**out,**data}

class StrataTurns:
    def __init__(self):
        self.cooldown=0
        self.clear()

    def clear(self):
        self.history=[]
        self.last=None
        self.tokens=0
        self.size=0
        self.chat_bytes=0
        self.chat_version=None
        self.last_msg=0
        self.public_reply=''

    def prepare(self,wire,system,metrics,chat=None):
        version=(chat.get('摘要截至',0),chat.get('暂缺至序号',0)) if chat else None
        if self.history and self.chat_version!=version:
            self.clear()
        if self.last and (wire.get('任务')!=self.last.get('任务') or
                         wire['即时']['帧']<=self.last['即时']['帧']):
            self.clear()
        if len(self.history)>=2*MAX_TURNS:
            self.clear()
        data=update(self.last,wire) if self.last else wire
        prompt=encode(data)
        if self.history and len(system.encode())+self.size-self.chat_bytes+len(prompt.encode())>MAX_BYTES:
            self.clear()
            data=wire
            prompt=encode(data)
        self.next_version=version
        self.next_msg=0
        self.added_chat=0
        if chat:
            rows=chat['消息']
            self.next_msg=rows[-1][0] if rows else chat.get('摘要截至',0)
            base=prompt
            fresh=None
            if self.history and self.chat_version==version:
                fresh=[r for r in rows if r[0]>self.last_msg]
                # The prior assistant turn already contains its exact public reply.
                if self.public_reply:
                    for i,row in enumerate(fresh):
                        if row[1]=='AI' and row[2]==self.public_reply:
                            fresh[i]=[row[0],'AI','见上轮队友发言']
                            break
            prompt=encode(with_chat(data,chat,metrics.get('chat_pending',()),fresh))
            self.added_chat=len(prompt.encode())-len(base.encode())
        metrics.update(history_turns=len(self.history)//2,
                       cache_mode='continuation' if self.history else ('fallback' if self.cooldown else 'snapshot'),
                       history_bytes=self.size,update_bytes=len(prompt.encode()))
        return prompt,self.history.copy()

    def accept(self,wire,prompt,answer,metrics,reply=None):
        if self.cooldown:
            self.cooldown-=1
            return
        if self.history:
            reused=metrics.get('cached_tokens')
            # A partial hit on the system prompt alone cannot pay for a growing transcript.
            if not self.tokens or not reused or reused<self.tokens*.75:
                metrics['cache_backoff']=True
                self.failed()
                return
        self.tokens=metrics.get('input_tokens',0)
        self.last=wire
        self.chat_version=getattr(self,'next_version',None)
        self.last_msg=getattr(self,'next_msg',0)
        self.public_reply=reply or ''
        self.chat_bytes+=getattr(self,'added_chat',0)
        # Strata's NemoChonk no-thinking template prefills an EMPTY block. Preserve
        # that boundary, then the exact visible response (never re-serialize it).
        self.history.extend([dict(role='user',content=prompt),
            dict(role='assistant',content=[dict(type='thinking',thinking=''),dict(type='text',text=answer)])])
        self.size+=len(prompt.encode())+len(answer.encode())+64

    def failed(self):
        if self.history:
            self.cooldown=12
        self.clear()
