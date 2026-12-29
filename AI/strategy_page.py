"""Read-only strategy page in the existing companion. No model or game access."""
import time

def counts(values):
    return '  '.join(f'{name} ×{n}' for name,n in values.items())

def changes(values):
    return '  '.join(f'{name} {n:+}' for name,n in values.items()) or '暂无净变化'

class StrategyPage:
    def __init__(self,w,tabs):
        self.w=w
        self.tab=w.button(tabs,'战略',lambda:w.select('strategy'))
        self.tab.pack(side='left',expand=True,fill='x')
        self.nav=w.framebox(w.body)
        self.live=w.button(self.nav,'当前',lambda:self.show(None))
        self.prev=w.button(self.nav,'上一版',lambda:self.turn(1))
        self.next=w.button(self.nav,'下一版',lambda:self.turn(-1))
        for b in (self.live,self.prev,self.next):
            b.pack(side='left',expand=True,fill='x')
        self.history=None
        self.last=0

    def visible(self,on):
        self.tab.configure(bg='#314454' if on else '#101923',fg='#6ee1bc' if on else '#a1b6c7')
        if on:
            self.nav.pack(fill='x',before=self.w.feed)
            self.show(None)
        else:
            self.nav.pack_forget()
            self.history=None

    def turn(self,step):
        w=self.w
        v=w.view.get('strategy',{})
        current=self.history or v.get('report') or {}
        ver=current.get('版本',v.get('version',0)+1)-step
        if ver>=v.get('version',0) and v.get('report'):
            self.show(None)
        elif ver>0:
            old=w.db.strategies(w.sid,v.get('version',0)-ver)
            if old and old['版本']==ver:
                self.show(old)

    def show(self,record):
        self.history=record
        self.refresh(force=True)

    def refresh(self,force=False):
        if not force and time.monotonic()-self.last<.8:
            return
        self.last=time.monotonic()
        w=self.w
        v=w.view.get('strategy',{})
        report=self.history or v.get('report')
        ver=v.get('version',0)
        version=report['版本'] if report else ver+1
        self.prev.configure(state='normal' if version>1 else 'disabled')
        self.next.configure(state='normal' if self.history and version<ver else 'disabled')
        self.live.configure(fg='#ffcd83' if self.history is None else '#a1b6c7')
        feed=w.feed
        pos=feed.yview()
        feed.configure(state='normal')
        feed.delete('1.0','end')
        def line(s,tag=''):
            feed.insert('end',str(s)+'\n',tag)
        try:
            if not v:
                line('等待战略情报…','muted')
                return
            if self.history:
                line(f"历史版本 V{version}　·　F{report['观测帧']}",'玩家')
                line(report.get('缘由','历史报告'),'muted')
                line(report['建议'])
                line('\n历史报告仅供回顾','muted')
                return
            mode={'shadow':'仅观察','advisory':'建议模式','off':'已关闭'}.get(v.get('mode'),'未启用')
            line(mode+'  ·  '+v.get('label','等待'),'AI' if v.get('enabled') else '玩家')
            if report:
                line(f"V{version}  ·  {v['age']} 秒前  ·  F{report['观测帧']}",'muted')
                line(report['建议'])
                if v.get('mode')=='advisory':
                    line(f"已送入 {v['passed']} 次战术决策，{v['accepted']} 次通过校验",'muted')
            elif v.get('enabled'):
                line('等待完整报告，战术自主决策。')
            if v.get('enabled'):
                line(f"{v.get('reason','')} · "+(f"最快 {v['next']} 秒后" if v['next'] else '等待空闲时段'),'muted')
            meta=v.get('metrics',{})
            if meta.get('total_ms'):
                line(f"上次耗时 {meta['total_ms']/1000:.2f} 秒 · 输出 {meta.get('output','—')} 词元",'muted')
            fact=v.get('snapshot',{})
            result=v.get('progress',{})
            if '实际净变化' in result:
                line('\n报告后的实况变化','AI')
                line(changes(result['实际净变化']))
            if recent:=result.get('近期决策'):
                line('\n战术反馈','AI')
                for item in reversed(recent):
                    line(f"F{item['帧']}  {item['战术意图']}")
                    if item.get('临场调整'):
                        line('调整 · '+item['临场调整'],'玩家')
                    if item.get('校验未通过数'):
                        line(f"校验未通过 {item['校验未通过数']} 项",'bad')
            for k in ('排产受理件数','放置受理次数','其他指令受理次数','未获确认或拒绝'):
                if result.get(k):
                    line(k,'玩家')
                    line(counts(result[k]))
            if cur:=fact.get('当前'):
                line('\n经济与战损','AI')
                line('  '.join(f'{k} {cur[k]}' for k in ('资金','矿车','矿场','电力余量','击杀','损失') if k in cur))
            if trend:=fact.get('近期变化'):
                line(f"近 {trend['经过秒']} 秒 · 最低资金 {trend['最低资金']}",'muted')
                line(changes(trend['净变化']))
            if fact.get('兵力'):
                line('\n兵力  ·  兵 / 车 / 空 / 建筑','AI')
                for side,stats in fact['兵力'].items():
                    if isinstance(stats,dict):
                        line(side+'  '+' / '.join(map(str,stats['兵车空建筑'])))
                        if stats['主要分布']:
                            line(counts(stats['主要分布']),'muted')
            for k,items in fact.get('科技',{}).items():
                if items:
                    line(k+'科技'+(' · 价格' if k.startswith('可建') else ''),'AI')
                    line('  '.join(f'{t} {n}' for t,n in items.items()))
            if places:=fact.get('区域观测'):
                line('\n已知区域','AI')
                for label,areas in places.items():
                    if isinstance(areas,list):
                        line(label+'  '+'、'.join(areas))
            if v.get('timing'):
                line('\n战术响应对照','AI')
                line('首字中位数 · 整轮 P95 · 复用率','muted')
                for name,data in v['timing'].items():
                    hit='—' if data['reuse'] is None else str(data['reuse'])+'%'
                    line(f"{name} · {data['n']} 次")
                    line(f"{data['first']:.2f}s  /  {data['p95']:.2f}s  /  {hit}",'muted')
        finally:
            feed.configure(state='disabled')
            feed.yview_moveto(0 if force or not pos else pos[0])
