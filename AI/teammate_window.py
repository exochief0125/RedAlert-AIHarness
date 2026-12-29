from settings_mo import read as options
_OPTS=options()
"""Foreground companion for one local AI seat. No model, credentials or game commands."""
import json
from pathlib import Path
import sqlite3
import sys
import time
import tkinter as tk
import uuid

from chat_store import Store
from memory_page import MemoryPage
from strategy_page import StrategyPage
from window_host import Host,composition_active,dpi_aware

BG='#101923'
CARD='#192733'
EDGE='#314454'
INK='#e8f1f5'
SOFT='#a1b6c7'
MINT='#6ee1bc'
GOLD='#ffcd83'
RED='#ff9188'
FONT='Microsoft YaHei UI'
SETTINGS=Path(__file__).with_name('teammate-settings.json')

def chat_status(dialog,answered):
    # A committed reply can arrive one panel refresh before the stream clears.
    parent=dialog.get('parent',0)
    state=dialog.get('status','空闲')
    if state=='空闲' or (parent and parent in answered):
        return '', ''
    prefix=f'#{parent} · ' if parent else ''
    elapsed=max(0,int(time.time()-(dialog.get('since') or time.time())))
    partial=(dialog.get('partial') or '') if state=='正在回复' else ''
    return f'{prefix}{state}  {elapsed}s',partial

def chat_budget(metrics):
    tok=metrics.get('chat_tokens',0)
    suffix=' · 已摘要' if metrics.get('chat_summary') else ''
    if metrics.get('chat_gap'):
        suffix=' · 摘要待重试'
    return f"聊天 {'≈' if metrics.get('chat_estimated') else ''}{tok:,} / {_OPTS['chat']:,}{suffix}"

def config():
    try:
        data=json.loads(SETTINGS.read_text(encoding='utf-8'))
        return max(200,min(600,int(data['width']))),[int(data['x']),int(data['y'])]
    except (OSError,ValueError,TypeError,KeyError):
        return 236,[12,70]

class Window:
    def __init__(self,root,wd,pid=None):
        self.root,self.wd=root,wd
        root.withdraw()
        root.overrideredirect(True)
        root.configure(bg=EDGE)
        root.title('VERA · 本地 AI 队友')
        self.db=Store(wd)
        self.sid=None
        self.frame=0
        self.view={}
        self.key=None
        self.answered=set()
        self.preview=None
        self.page='chat'
        self.fold=False
        self.width,self.offset=config()
        self.width=_OPTS['width'] or self.width
        self.scale=max(1,min(2.5,root.winfo_fpixels('1i')/96))
        self.width_px=self.px(self.width)
        self.small=self.px(11)
        self.text=self.px(12)
        self.normal=(FONT,-self.text)
        self.bold=(FONT,-self.text,'bold')
        self.start=time.monotonic()
        self.make()
        root.geometry(f'{self.width_px}x{self.px(_OPTS["height"])}+0+0')
        root.protocol('WM_DELETE_WINDOW',self.collapse)
        root.bind('<Escape>',self.back)
        self.host=Host(root,pid) if pid else None
        self.refresh()

    def px(self,n):
        return round(n*self.scale)

    def framebox(self,parent,bg=BG,**kw):
        return tk.Frame(parent,bg=bg,bd=0,**kw)

    def label(self,parent,text='',fg=INK,bold=False,**kw):
        return tk.Label(parent,text=text,fg=fg,bg=parent['bg'],anchor='w',bd=0,
                        font=self.bold if bold else self.normal,**kw)

    def button(self,parent,word,fn,fg=MINT,bg=None):
        return tk.Button(parent,text=word,command=fn,bd=0,relief='flat',takefocus=0,
                         padx=self.px(5),pady=self.px(3),cursor='hand2',font=self.bold,
                         bg=bg or parent['bg'],fg=fg,activebackground=EDGE,activeforeground=INK)

    def make(self):
        shell=self.framebox(self.root)
        shell.pack(fill='both',expand=True,padx=1,pady=1)
        bar=self.framebox(shell,CARD)
        bar.pack(fill='x')
        self.toggle=self.button(bar,'收起',self.collapse)
        self.toggle.pack(side='right',padx=self.px(4))
        self.brand=self.label(bar,'●  本地 AI   /   队友 02',MINT,True,cursor='fleur')
        self.brand.pack(fill='x',expand=True,padx=self.px(9),pady=self.px(6))
        for w in (bar,self.brand):
            w.bind('<ButtonPress-1>',self.start_drag)
            w.bind('<B1-Motion>',self.drag)
            w.bind('<ButtonRelease-1>',self.save)
            w.bind('<Double-Button-1>',lambda e:self.collapse())
        self.body=self.framebox(shell)
        self.body.pack(fill='both',expand=True,padx=self.px(9))
        head=self.framebox(self.body)
        head.pack(fill='x',pady=(self.px(7),0))
        self.tick=self.label(head,'',SOFT)
        self.tick.pack(side='right')
        self.status=self.label(head,'等待战场',GOLD,True)
        self.status.pack(side='left')
        # Live player task is independent of the AI's current goal and tab.
        # Wrap at the actual window width; long messages scroll inside the
        # card without pushing the chat composer or tabs out of the window.
        self.priority_text=''
        self.priority_slot=self.framebox(self.body)
        self.priority_slot.pack(fill='x')
        self.priority_card=self.framebox(self.priority_slot,CARD)
        self.priority=tk.Text(self.priority_card,height=2,width=1,wrap='char',
                              bg=CARD,fg=INK,font=self.normal,borderwidth=0,
                              highlightthickness=0,cursor='arrow',takefocus=0,
                              padx=self.px(4),pady=self.px(3),state='disabled')
        self.priority.tag_configure('title',foreground=GOLD,font=self.bold)
        self.priority.pack(side='left',fill='x',expand=True)
        self.priority_scroll=tk.Scrollbar(self.priority_card,command=self.priority.yview,
                                          width=self.px(9),takefocus=0,highlightthickness=0)
        self.priority.configure(yscrollcommand=self.priority_scroll_changed)
        self.details=self.framebox(self.body)
        self.plan=self.label(self.details,'等待首次决策',bold=True)
        self.plan.pack(fill='x',pady=(self.px(3),self.px(6)))
        econ=self.framebox(self.details,CARD)
        econ.pack(fill='x')
        line=self.framebox(econ,CARD)
        line.pack(fill='x',padx=self.px(6),pady=(self.px(5),0))
        self.power=self.label(line,'电力 —',MINT,True)
        self.power.pack(side='right')
        self.money=self.label(line,'资金 —',bold=True)
        self.money.pack(side='left')
        self.mines=self.label(econ,'矿场 —    矿车 —',SOFT)
        self.mines.pack(fill='x',padx=self.px(6),pady=(0,self.px(5)))
        self.queue=self.label(self.details,'暂无排产',SOFT,justify='left')
        self.queue.pack(fill='x',pady=self.px(4))
        self.latest=self.label(self.details,'等待行动',justify='left',wraplength=self.width_px-self.px(24))
        self.latest.pack(fill='x')
        self.latency=self.label(self.details,'',SOFT)
        self.latency.configure(font=(FONT,-self.small))
        self.latency.pack(fill='x',pady=self.px(4))
        tabs=self.framebox(self.body)
        tabs.pack(fill='x',pady=(self.px(4),self.px(2)))
        self.chat_btn=self.button(tabs,'对话',lambda:self.select('chat'))
        self.chat_btn.pack(side='left',expand=True,fill='x')
        self.log_btn=self.button(tabs,'行动',lambda:self.select('actions'))
        self.log_btn.pack(side='left',expand=True,fill='x')
        self.foot=self.framebox(self.body)
        self.foot.pack(side='bottom',fill='x',pady=(self.px(3),self.px(5)))
        self.size_handle=self.label(self.foot,'◢',SOFT,cursor='size_we')
        self.size_handle.pack(side='right')
        self.size_handle.bind('<ButtonPress-1>',self.start_drag)
        self.size_handle.bind('<B1-Motion>',self.resize)
        self.size_handle.bind('<ButtonRelease-1>',self.save)
        self.hint=self.label(self.foot,_OPTS['hotkey']+' 对话 · Esc 返回',SOFT)
        self.hint.configure(font=(FONT,-self.small))
        self.hint.pack(fill='x',expand=True)
        self.compose=self.framebox(self.body,CARD)
        self.compose.pack(side='bottom',fill='x')
        self.send_btn=self.button(self.compose,'发送',self.send,BG,MINT)
        self.send_btn.pack(side='right',padx=self.px(4))
        self.input=tk.Text(self.compose,height=2,width=1,wrap='char',bg=CARD,fg=INK,font=self.normal,
                           insertbackground=MINT,padx=self.px(5),pady=self.px(5),bd=0,highlightthickness=0)
        self.input.pack(fill='both',expand=True)
        self.input.bind('<Return>',self.submit)
        self.input.bind('<KP_Enter>',self.submit)
        self.budget=self.label(self.body,'',SOFT)
        self.budget.configure(font=(FONT,-self.small),justify='left')
        self.budget.pack(side='bottom',fill='x',pady=self.px(3))
        self.feed=tk.Text(self.body,height=1,width=1,wrap='char',bg=BG,fg=INK,font=self.normal,
                           spacing1=self.px(2),spacing3=self.px(3),borderwidth=0,
                           highlightthickness=0,state='disabled',cursor='arrow',takefocus=0)
        self.feed.pack(fill='both',expand=True)
        for tag,color in [('AI',MINT),('玩家',GOLD),('muted',SOFT),('bad',RED),('good',MINT)]:
            self.feed.tag_configure(tag,foreground=color,font=(FONT,-self.small,'bold'))
        self.memory=MemoryPage(self,tabs)
        self.strategy=StrategyPage(self,tabs)
        self.map_page=None
        if _OPTS.get('vision'):
            from map_page import MapPage
            self.map_page=MapPage(self,tabs)
            for button in tabs.winfo_children():
                button.configure(padx=self.px(1))
        self.select('chat')

    def priority_scroll_changed(self,first,last):
        self.priority_scroll.set(first,last)
        if float(first)>0 or float(last)<1:
            if not self.priority_scroll.winfo_manager():
                self.priority_scroll.pack(side='right',fill='y',before=self.priority)
        elif self.priority_scroll.winfo_manager():
            self.priority_scroll.pack_forget()

    def show_priority(self,text):
        if text==self.priority_text:
            return
        self.priority_text=text
        self.priority.configure(state='normal')
        self.priority.delete('1.0','end')
        if text:
            self.priority.insert('end','玩家任务  ','title')
            self.priority.insert('end',text)
            self.priority.yview_moveto(0)
            self.priority_card.pack(fill='x',pady=(self.px(4),0))
        else:
            self.priority_card.pack_forget()
        self.priority.configure(state='disabled')

    def select(self,page):
        old=getattr(self,'page','chat')
        if hasattr(self,'memory') and (page=='memory')!=(old=='memory'):
            self.memory.visible(page=='memory')
        if (page=='strategy')!=(old=='strategy'):
            self.strategy.visible(page=='strategy')
        if getattr(self,'map_page',None) and (page=='map')!=(old=='map'):
            self.map_page.visible(page=='map')
        self.page=page
        if page=='actions':
            self.details.pack(fill='x',before=self.feed)
        else:
            self.details.pack_forget()
        self.chat_btn.configure(bg=EDGE if page=='chat' else BG,fg=MINT if page=='chat' else SOFT)
        self.log_btn.configure(bg=EDGE if page=='actions' else BG,fg=MINT if page=='actions' else SOFT)
        self.key=None

    def start_drag(self,e):
        self.origin=(e.x_root,e.y_root,*self.offset,self.width)

    def drag(self,e):
        x,y,dx,dy,_=self.origin
        self.offset=[dx+e.x_root-x,dy+e.y_root-y]
        if self.host:
            _,_,w,h=self.host.rect
            self.offset=[max(0,min(self.offset[0],w-self.width_px)),
                         max(0,min(self.offset[1],h-self.px(34 if self.fold else _OPTS["height"])))]
        self.position()

    def resize(self,e):
        self.width=max(200,min(600,self.origin[4]+round((e.x_root-self.origin[0])/self.scale)))
        self.width_px=self.px(self.width)
        self.latest.configure(wraplength=self.width_px-self.px(24))
        self.position()

    def save(self,e):
        try:
            SETTINGS.write_text(json.dumps(dict(width=self.width,x=self.offset[0],y=self.offset[1])),encoding='utf8')
        except OSError:
            pass

    def collapse(self):
        self.fold=not self.fold
        self.toggle.config(text='展开' if self.fold else '收起')
        if self.fold:
            self.body.pack_forget()
            self.back()
        else:
            self.body.pack(fill='both',expand=True,padx=self.px(9))
        self.position()

    def back(self,event=None):
        if composition_active():
            return
        self.root.focus_set()
        if self.host:
            self.host.focus_game()
        return 'break'

    def submit(self,e):
        if e.state&1 or composition_active():
            return
        self.send()
        return 'break'

    def send(self):
        text=self.input.get('1.0','end-1c').strip()
        if not text:
            return
        if self.page=='memory':
            self.memory.submit(text)
            return
        if not self.sid:
            self.hint.config(text='请等待游戏席位就绪',fg=GOLD)
            return
        try:
            mid=self.db.post(self.sid,text,self.frame,uuid.uuid4().hex)
        except (sqlite3.Error,ValueError) as exc:
            self.hint.config(text=str(exc) if isinstance(exc,ValueError) else '暂未发送，请重试',fg=RED)
            return
        self.input.delete('1.0','end')
        self.hint.config(text=_OPTS['hotkey']+' 对话 · Esc 返回',fg=SOFT)
        self.memory.posted(mid,text)
        self.select('chat')
        self.refresh()
        self.back()

    def position(self):
        if not self.host:
            return
        size=(self.width_px,self.px(34 if self.fold else _OPTS["height"]))
        if self.host.poll(self.offset,size):
            if self.root.focus_get()==self.input:
                self.back()
            else:
                if self.fold:
                    self.collapse()
                self.select('chat')
                self.host.focus_chat()
                self.input.focus_set()

    def render(self,items):
        pos=self.feed.yview()
        at_end=not self.key or not pos or pos[1]>.96
        self.feed.configure(state='normal')
        self.feed.delete('1.0','end')
        if self.page=='chat':
            self.answered={parent for _,role,_,_,_,parent in items if role=='AI' and parent}
            if not items:
                self.feed.insert('end','向队友发送消息\n','AI')
                self.feed.insert('end','例如  “你守矿区，我去北面。”\n有问题直接问，平时只通知关键战略。\n','muted')
            for i,role,text,seen,frame,parent in items:
                self.feed.insert('end',('我' if role=='玩家' else 'AI')+f'  #{i}  ',role)
                note='等待送达' if seen is None else f'已送达 · 帧 {seen}'
                if role=='AI':
                    note=f'回复 #{parent}' if parent else '队友消息'
                elif i in self.answered:
                    note='已回复'
                self.feed.insert('end',note+'\n','muted')
                self.feed.insert('end',text+'\n')
            self.feed.mark_set('preview','end-1c')
            self.feed.mark_gravity('preview','left')
            self.preview=None
        else:
            for frame,kind,body in items:
                tag='bad' if kind in ('拒绝','异常','拦截','未确认') else 'good' if kind in ('结果','在场') else 'muted'
                self.feed.insert('end',f'{frame}  {kind}\n',tag)
                self.feed.insert('end',body+'\n')
            if not items:
                self.feed.insert('end','等待行动记录…','muted')
        self.feed.configure(state='disabled')
        if at_end:
            self.feed.see('end')
        else:
            self.feed.yview_moveto(pos[0])

    def refresh_chat(self,sid,dialog,metrics):
        # Message IDs, not simulation frames, distinguish concurrent sends. A
        # change to an earlier seen flag need not change the newest unread ID.
        end=self.db.latest(sid)
        key=(sid,'chat',end,tuple(self.db.pending_ids(sid,end)))
        if key!=self.key:
            self.render(self.db.rows(sid,upto=end))
            self.key=key
        status,partial=chat_status(dialog,self.answered)
        budget=chat_budget(metrics)
        self.budget.configure(text=status+'\n'+budget if status else budget,
                              fg=GOLD if '重试' in status else MINT if status else SOFT)
        parent=dialog.get('parent')
        preview=(parent,partial) if partial else None
        if preview==self.preview:
            return
        # The preview never enters history. Do not replace earlier lines,
        # steal focus from the IME, or move someone reading older messages.
        feed=self.feed
        follow=feed.yview()[1]>.96
        feed.configure(state='normal')
        try:
            feed.delete('preview','end-1c')
            if partial:
                heading=f'AI  ·  回复 #{parent}' if parent else 'AI  ·  正在回复'
                feed.insert('end',heading+'\n','AI')
                feed.insert('end',partial)
            self.preview=preview
        finally:
            feed.configure(state='disabled')
        if follow:
            feed.see('end')

    def refresh(self):
        sid,v=self.db.panel()
        if not sid:
            return
        if self.sid and self.sid!=sid:
            self.select('chat')
            self.memory.draft=''
            self.input.delete('1.0','end')
            self.key=None
        self.sid=sid
        self.frame=v.get('frame',0)
        self.view=v
        elapsed=max(0,int(time.time()-v.get('since',time.time())))
        stale=time.time()-v.get('stamp',time.time())>6
        state=v.get('status','等待战场')
        if stale:
            state='等待战况更新'
        elif state in ('正在决策','整理聊天记录'):
            state+=f' {elapsed}s'
        self.status.configure(text=state,fg=GOLD if stale or '忙' in state or '异常' in state else MINT)
        self.tick.configure(text=f'F {self.frame}')
        self.show_priority(v.get('priority') or '')
        self.plan.configure(text=v.get('goal') or v.get('plan') or '等待决策')
        self.money.configure(text=f"资金 {v.get('money',0):,}")
        supply,drain=v.get('power',[0,0])
        margin=supply-drain
        self.power.configure(text=f'电力 {margin:+}',fg=RED if margin<0 else MINT)
        self.mines.configure(text=f"矿场 {v.get('mines',0)}   矿车 {v.get('miners',0)}   电 {supply}/{drain}")
        self.queue.configure(text='\n'.join(v.get('queues',[])[:4]) or '当前无排产')
        actions=self.db.actions(sid,120) if self.page=='actions' else []
        if actions:
            _,kind,body=actions[-1]
            self.latest.configure(text=f'{kind}  {body[:26]}'+('…' if len(body)>26 else ''),fg=GOLD if kind in ('拒绝','异常','拦截') else INK)
        m=v.get('metrics') or {}
        first=m.get('first_text_s')
        cache=m.get('cached_tokens')
        self.latency.configure(text=(f"首字 {first:.1f}s   复用 {cache or 0}/{m.get('input_tokens','—')}" if first is not None else '本机模型 · 等待响应'))
        dialog=v.get('dialog') or {}
        chat_metrics=dialog.get('metrics') if dialog else m
        if self.page=='chat':
            self.refresh_chat(sid,dialog,chat_metrics or {})
            return
        self.budget.configure(text=chat_budget(chat_metrics or {}),fg=SOFT)
        if self.page=='map':
            sent=m.get('map_frame')
            info='接口拒图，已用文字' if m.get('map_rejected') else (f'附图帧 {sent}' if sent else '文字情报')
            self.budget.configure(text='上轮战术 · '+info)
            self.map_page.refresh()
            return
        if self.page=='strategy':
            self.strategy.refresh()
            return
        if self.page=='memory':
            self.memory.refresh()
            return
        key=(sid,self.page,actions,v.get('plan'),tuple(v.get('queues',())))
        if key!=self.key:
            self.render(actions+[(self.frame,'战略',v.get('plan') or '待定')]+
                        [(self.frame,'队列',q) for q in v.get('queues',[])])
        self.key=key

    def pump(self):
        if (self.wd/'closed').exists() or (self.wd/'spawn_result.json').is_file():
            self.close()
            return
        self.position()
        now=time.monotonic()
        if now-self.start>.25 and not self.fold and (not self.host or self.host.visible):
            try:
                self.refresh()
            except sqlite3.Error:
                self.status.configure(text='等待连接',fg=GOLD)
            self.start=now
        self.root.after(75,self.pump)

    def close(self):
        self.memory.close()
        self.db.close()
        self.root.destroy()

def main(wd):
    dpi_aware()
    root=tk.Tk()
    window=Window(root,wd,int((wd/'pid').read_text()))
    window.pump()
    root.mainloop()

if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
