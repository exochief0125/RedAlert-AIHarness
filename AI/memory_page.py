from settings_mo import read as options
_OPTS=options()
"""Companion memory tab. Reads local evidence and manages preferences; never sends orders."""
import json,sqlite3,time
from session_context import tasks,inspect
from team_archive import Library,real_run,summary,RESULT,DB_ERRORS,preference

class MemoryPage:
    def __init__(self,w,tabs):
        self.w=w
        self.library=None
        self.tab=w.button(tabs,'记忆',lambda:w.select('memory'))
        self.tab.pack(side='left',expand=True,fill='x')
        self.nav=w.framebox(w.body)
        for title,page in [('本局','live'),('偏好','notes'),('往局','games'),('请求','prompt')]:
            w.button(self.nav,title,lambda p=page:self.show(p)).pack(side='left',expand=True,fill='x')
        self.mode='live'
        self.draft=''
        self.query=''
        self.index=0
        self.editing=None
        self.last=0
        self.confirm=None
        self.notice=''
        self.game=None
        self.offset=0

    def posted(self,mid,text):
        w=self.w
        cmd=preference(text)
        if not cmd or not real_run(w.wd):
            return
        try:
            if not self.library:
                self.library=Library(w.wd.parent.parent)
            status=self.library.change(*cmd,source=f'{w.wd.name}/{w.sid}/{mid}')
            w.hint.configure(text=status+' · '+cmd[0])
        except DB_ERRORS:
            w.hint.configure(text='已发出，等待保存偏好',fg='#ffcd83')

    def close(self):
        if self.library:
            self.library.close()

    def visible(self,on):
        w=self.w
        self.tab.configure(bg=w.log_btn['bg'] if not on else '#314454',fg='#6ee1bc' if on else '#a1b6c7')
        if on:
            self.nav.pack(fill='x',before=w.feed)
            self.draft=w.input.get('1.0','end-1c')
            self.show('live')
        else:
            self.nav.pack_forget()
            self.input(self.draft)
            w.send_btn.configure(text='发送')
            w.hint.configure(text=_OPTS['hotkey']+' 对话 · Esc 返回',fg='#a1b6c7')

    def input(self,value):
        box=self.w.input
        box.delete('1.0','end')
        box.insert('1.0',value)

    def show(self,mode):
        self.mode=mode
        self.confirm=None
        self.editing=None
        self.index=self.offset=0
        self.query=self.notice=''
        self.input('')
        self.w.send_btn.configure(text='保存' if mode=='notes' else '搜索')
        self.w.hint.configure(text='名称=内容 · 保存到下局' if mode=='notes' else '输入关键词查聊天原文',fg='#a1b6c7')
        self.render()

    def link(self,label,fn):
        feed=self.w.feed
        name='mem'+str(self.links)
        self.links+=1
        feed.tag_configure(name,foreground='#6ee1bc',underline=1)
        feed.tag_bind(name,'<Button-1>',lambda e:fn())
        feed.insert('end',label,name)
        feed.insert('end','  ')

    def line(self,body,tag=''):
        self.w.feed.insert('end',str(body)+'\n',tag)

    def edit(self,n):
        self.editing=(n['slot'],n['id'])
        self.input(n['slot']+'='+n['body'])
        self.w.input.focus_set()

    def remove(self,key,fn):
        if self.confirm!=key:
            self.confirm=key
            self.w.hint.configure(text='再次点击确认 · 原始记录保留',fg='#ffcd83')
            return
        self.confirm=None
        try:
            fn()
            self.show(self.mode)
        except DB_ERRORS as exc:
            self.w.hint.configure(text=str(exc) if isinstance(exc,ValueError) else '暂未更改，请重试',fg='#ff9188')

    def submit(self,text):
        try:
            if self.mode=='notes':
                if not self.library:
                    raise ValueError('长期记忆暂不可用')
                pair=text.replace('＝','=',1).split('=',1)
                if len(pair)!=2 or not pair[1].strip():
                    raise ValueError('示例：开局=先发展经济')
                if self.editing and pair[0].strip()!=self.editing[0]:
                    raise ValueError('编辑时请保留原名称')
                self.notice=self.library.change(*pair,expected=self.editing[1] if self.editing else None)
                self.editing=None
            else:
                self.mode='search'
                self.query=text[:150]
                self.notice=''
            self.input('')
            self.render()
        except DB_ERRORS as exc:
            self.w.hint.configure(text=str(exc) if isinstance(exc,ValueError) else '暂未更改，请重试',fg='#ff9188')

    def refresh(self):
        if self.mode=='live' and time.monotonic()-self.last>1:
            self.render(keep=True)

    def render(self,keep=False):
        w=self.w
        self.last=time.monotonic()
        pos=w.feed.yview()
        w.feed.configure(state='normal')
        w.feed.delete('1.0','end')
        for tag in w.feed.tag_names():
            if tag.startswith('mem'):
                w.feed.tag_delete(tag)
        self.links=0
        try:
            if not self.library and real_run(w.wd):
                self.library=Library(w.wd.parent.parent)
            if self.notice:
                self.line(self.notice,'good')
            if self.mode=='live':
                self.live()
            elif self.mode=='prompt':
                self.requests()
            elif not self.library:
                self.line('本局未启用跨局记忆。','muted')
            else:
                getattr(self,self.mode)()
        except DB_ERRORS:
            self.line('记忆暂不可用，请稍后再试。','bad')
        finally:
            w.feed.configure(state='disabled')
            w.feed.yview_moveto(pos[0] if keep and pos else 0)

    def live(self):
        w=self.w
        row=w.db.db.execute('SELECT frame,body FROM memory_view WHERE sid=?',(w.sid,)).fetchone()
        metrics=w.view.get('metrics',{})
        if metrics.get('trimmed_memory'):
            self.line('超出预算，这轮未附加记忆。','bad')
        elif metrics.get('compact_memory'):
            self.line('超出预算，这轮仅保留精简记忆。','muted')
        if 'past_lessons' in metrics:
            self.line(f"最近决策请求含 {metrics['past_lessons']} 条往局经验，{metrics['setback_areas']} 处本局受挫记录。",'muted')
        self.line('当前战略','AI')
        self.line(w.view.get('plan') or '尚未制定')
        for mid,frame,state,goal in tasks(w.db.db,w.sid)[:8]:
            self.line(f'AI 自报 #{mid} · {state} · F{frame}','玩家')
            self.line(goal)
        if not row:
            self.line('等待下一次决策…','muted')
            return
        data=json.loads(row[1])
        self.line(f'\n决策快照 · F{row[0]}','AI')
        e=data['经济']
        self.line(f"在产欠款 {e.get('在产实际欠款','—')} · 排队现价 {e.get('排队按现价合计','—')}")
        self.line('扣款后预算 '+str(data.get('余款') if data.get('余款') is not None else '未确定'))
        for label,values in data['本轮记忆'].items():
            if label=='本局协作自报':
                continue
            self.line('\n'+label,'AI')
            if isinstance(values,dict):
                for k,v in values.items():
                    self.line(f'{k} · {v}')
            else:
                for v in values:
                    self.line(' · '.join(map(str,v)) if isinstance(v,list) else v)
        for label,counts in data['本局累计'].items():
            self.line('\n'+label,'AI')
            self.line('　'.join(f'{k}×{v}' for k,v in counts.items()))

    def notes(self):
        self.line('跨局偏好 · 每轮最多 8 条','AI')
        self.line('在下方输入 名称=内容。相同名称会更新，临时战术请在对话页发送。\n','muted')
        for n in self.library.notes():
            self.line(n['slot'],'玩家')
            self.line(n['body'])
            if n['src']:
                self.line(n['src'].split('/')[0]+' #'+n['src'].split('/')[-1],'muted')
            self.link('编辑',lambda n=n:self.edit(n))
            self.link('忘记',lambda n=n:self.remove(n['id'],lambda:self.library.change(n['slot'],'',expected=n['id'])))
            self.line('\n')

    def games(self):
        stats=self.library.stats()
        self.line(f"{stats['胜']} 胜  {stats['负']} 负  ·  {stats['未结算或退出']} 局未结算或退出",'AI')
        games=self.library.games(self.offset+11)[self.offset:]
        if self.offset:
            self.link('更新',lambda:self.browse(-10))
        if len(games)>10:
            self.link('更早',lambda:self.browse(10))
        self.line('')
        for run,title in self.library.db.execute('SELECT g.run,g.title FROM games g JOIN hidden h ON h.run=g.run ORDER BY day DESC'):
            self.line('已排除 '+title+' '+run[5:20],'muted')
            self.link('恢复',lambda run=run:self.remove(run,lambda:self.library.unhide(run)))
            self.line('')
        for g in games[:10]:
            self.line('\n'+g['title']+' · '+RESULT[g['result']],'玩家')
            self.line(g['day'][:15],'muted')
            self.line(summary(json.loads(g['facts'])))
            self.link('详情',lambda g=g:self.details(g))
            self.link('排除此局',lambda g=g:self.remove(g['run'],lambda:self.library.hide(g['run'])))
            self.line('')

    def browse(self,step):
        self.offset=max(0,self.offset+step)
        self.render()

    def details(self,g):
        self.game=g
        self.mode='detail'
        self.render()

    def detail(self):
        g=self.game
        self.link('返回战绩',lambda:self.show('games'))
        self.line('\n'+g['title']+' · '+RESULT[g['result']],'玩家')
        self.line(g['run'],'muted')
        self.line('复盘建议 · 待验证','AI')
        self.line(g['review'] or '仅有观测记录')
        for name,v in json.loads(g['facts']).items():
            self.line('\n'+name,'AI')
            if isinstance(v,dict):
                self.line('　'.join(f'{a} {b}' for a,b in v.items()))
            elif isinstance(v,list):
                self.line('、'.join(v))
            else:
                self.line(v)

    def search(self):
        self.line('聊天原文 · '+self.query,'AI')
        here=self.w.db.db.execute('SELECT id,role,body FROM messages WHERE sid=? AND instr(lower(body),lower(?))>0 ORDER BY id DESC LIMIT 10',
                                 (self.w.sid,self.query)).fetchall()
        for i,role,body in here:
            self.line(f'\n本局 #{i} · {role}','玩家')
            self.line(body)
        old=self.library.search(self.query)
        for hit in old:
            self.line('\n'+hit['title']+' · '+hit['run'].split('-',1)[-1][:15],'玩家')
            for i,who,text in self.library.related(hit):
                self.line(f'#{i} {who}　{text}')
        if not old and not here:
            self.line('没有找到相关消息。','muted')

    def requests(self):
        row=inspect(self.w.db.db,self.w.sid,self.index)
        if not row:
            self.line('暂时没有请求记录。','muted')
            return
        count=self.w.db.db.execute('SELECT count(*) FROM requests WHERE sid=?',(self.w.sid,)).fetchone()[0]
        self.line(f'{row[1]} · F{row[0]} · {count-self.index}/{count}','AI')
        if self.index:
            self.link('更新一轮',lambda:self.turn(-1))
        if self.index+1<count:
            self.link('更早一轮',lambda:self.turn(1))
        self.line('\n')
        for msg in row[2]['messages']:
            self.line(msg['role'],'玩家')
            self.line(str(msg['content'])+'\n')
        self.line(json.dumps({k:v for k,v in row[2].items() if k!='messages'},ensure_ascii=False),'muted')

    def turn(self,step):
        self.index=max(0,self.index+step)
        self.render()
