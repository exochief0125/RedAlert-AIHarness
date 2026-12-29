"""Economy observations for the local player. Never submits commands or model requests."""
from collections import Counter, deque

# MO 3.3.6 economy roles only. Availability and prices always come from VERA.
REFINERIES={'GAREFN':'CMIN','NAREFN':'HARV','YARIREFN':'YMIN','FAREFN':'NMIN'}
# Standard MO 3.3.6 generators. Upgrade attachments are not standalone plants.
POWER={'GAPOWR','GAROD','NAPOWR','NANRCT','YAPOWR','FATRAP'}
DOCKS=set(REFINERIES)|{'YAMREF','CAREFN','GAOREP','GAREF','NAREF'}
MINERS=set(REFINERIES.values())|{'UMIN','UMINW','CMON','UMON','HORV','YMON'}
VEHICLE_PLANTS={'GAWEAP','NAWEAP','YAWEAP','FAWEAP','GAWEAPB','NAWEAPB','YAWEAPB','FAWEAPB'}
CASH_BUILDINGS={'CAOILD','CABANK','GAOREP','NAINDP','NACLON','FAREPR'}
WINDOW=600

class Economy:
    def __init__(self):
        self.seat=None
        self.samples=deque()
        self.prices={}

    def observe(self,s):
        seat=(s['session'],s['house'])
        frame=s['frame']
        if seat!=self.seat or (self.samples and frame<self.samples[-1][0]):
            self.samples.clear()
            self.prices.clear()
            self.seat=seat
        if self.samples and self.samples[-1][0]==frame:
            self.samples.pop()
        self.samples.append((frame,s['money']))
        while frame-self.samples[0][0]>WINDOW:
            self.samples.popleft()
        # A structure may disappear from buildable as soon as it is ordered.
        for item in s['buildable']:
            if type(item.get('cost')) is int and item['cost']>=0:
                self.prices[item['type']]=item['cost']

    def summary(self,s,own,options):
        if (self.seat!=(s['session'],s['house']) or not self.samples
            or self.samples[-1]!=(s['frame'],s['money'])):
            self.observe(s)
        money=s['money']
        output,drain=s['power']
        info=dict(电力余量=output-drain)
        start,was=self.samples[0]
        if s['frame']>start:
            info['统计帧数']=s['frame']-start
            info['资金净变化']=money-was
        # Cash is a live house reading. Only the active product has a locked
        # balance. Each tail item will be repriced by VERA when it starts.
        ledger=s.get('commitments')
        active=Counter()
        unknown=remaining=0
        if isinstance(ledger,list):
            head_cost=tail_cost=0
            for line in ledger:
                if t:=line.get('head'):
                    active[t]+=1
                    balance=line.get('balance')
                    if type(balance) is int and balance>=0:
                        head_cost+=balance
                    else:
                        unknown+=1
                for t,quote in line['tail']:
                    active[t]+=1
                    if type(quote) is int:
                        tail_cost+=max(0,quote)
                    else:
                        unknown+=1
            observed=sum(f.get('queued',1) for f in s['factories'].values())
            unknown+=max(0,observed-sum(active.values()))
            remaining=head_cost+tail_cost
            info.update(在产实际欠款=head_cost,排队按现价合计=tail_cost)
            if active:
                info['引擎在产及排队数量']=dict(active)
        else:
            # Older recordings contain only the first product and queue length.
            for f in s['factories'].values():
                product=f.get('type')
                if product:
                    active[product]+=1
                unknown+=max(0,f.get('queued',1)-int(bool(product)))
                if f.get('ready') or not product:
                    continue
                price=self.prices.get(product)
                progress=f.get('progress')
                if price is None or type(progress) is not int or not 0<=progress<=100:
                    unknown+=1
                else:
                    remaining+=(price*(100-progress)+99)//100
            if remaining or unknown:
                info['在产已知剩余费用估算']=remaining
        if unknown:
            info['未计价排队件数']=unknown

        buildings=Counter(u['type'] for u in own if u['kind']==3 and not u.get('constructing'))
        miners=[u for u in own if u['kind']!=3 and u['type'] in MINERS]
        docks=sum(buildings[k] for k in DOCKS)
        info.update(矿场数=docks,矿车数=len(miners))
        if miners:
            info['矿车任务数']=dict(Counter({10:'采矿指令',7:'进入',16:'卸载'}.get(
                u.get('mission'),'其他') for u in miners))
            if all(isinstance(u.get('Storage'),int) for u in miners):
                info['载矿总份数']=sum(u['Storage'] for u in miners)
        cash={k:v for k,v in buildings.items() if k in CASH_BUILDINGS}
        if cash:
            info['其他潜在收入建筑']=cash

        offers=options.price
        def available(types):
            return {k:v for k,v in offers.items() if k in types and type(v) is int}
        incoming=sorted(active.keys() & MINERS)
        refinery=sorted(active.keys() & REFINERIES.keys())
        if incoming:
            info['矿车生产中或待出厂']=incoming
        if refinery:
            info['矿场生产中或待放置']=refinery
        if plants:=available(POWER):
            info['可建发电设施及价格']=plants
        if docks and not refinery and (choices:=available(REFINERIES)):
            info['可增建矿场及价格']=choices
        if docks and miners and not incoming and (choices:=available(MINERS)):
            info['可增购矿车及价格']=choices
        if not docks and not refinery:
            if choices:=available(REFINERIES):
                info['可建矿场及价格']=choices
            elif options.deploy and any(k in ('GACNST','NACNST','YACNST','FACNST')
                                        for k in options.deploy.values()):
                info['开局']='基地车可展开，尚无矿场'
        if docks and not miners and not incoming:
            info['采矿风险']='有矿场但无在场矿车'
            if choices:=available(MINERS):
                info['可补矿车及价格']=choices
                if not unknown and ledger is None:
                    info['补最便宜矿车并付已知余款后预计结余']=money-remaining-min(choices.values())
            elif active.keys() & VEHICLE_PLANTS:
                info['矿车生产条件']='战车工厂在建或待放置'
            elif plants:=available(VEHICLE_PLANTS):
                info['可建战车工厂及价格']=plants
        if money<=0 and (remaining or unknown):
            info['资金风险']='余额耗尽，检查生产进度'
        elif remaining>money:
            info['资金风险']='余额不足以付清已知在产项目'
        if output<drain:
            info['供电风险']='缺电'
        return info
