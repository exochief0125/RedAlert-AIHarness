"""Seat-local observations and bounded evidence from completed games. No orders."""
import configparser
import hashlib
import json
from pathlib import Path
import sqlite3
from collections import Counter,deque
from economy import DOCKS,MINERS
from war_lessons import update as update_sortie

def scope(wd):
    config=configparser.ConfigParser(interpolation=None)
    config.read(wd/'spawn.ini',encoding='utf-8-sig')
    keys=[config.get(k,'Multi2') for k in ('HouseCountries','HouseHandicaps')]
    keys.append(config.get('SpawnLocations','Multi2',fallback='random'))
    return json.dumps(['MO336',2,hashlib.sha256((wd/'spawnmap.ini').read_bytes()).hexdigest(),*keys],
                      separators=(',',':'))

class Experience:
    """The persistent store contains numbers and categories only, never targets or plans."""
    def __init__(self,path=':memory:'):
        self.db=sqlite3.connect(path,timeout=.25)
        try:
            self.db.execute('CREATE TABLE IF NOT EXISTS evidence(scope TEXT, run TEXT, category TEXT, '
                            'recovered INTEGER, PRIMARY KEY(scope,run,category))')
        except sqlite3.Error:
            self.close()
            raise

    def save(self,scope_id,run,evidence):
        with self.db:
            self.db.executemany('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?)',
                [(scope_id,run,k,int(v)) for k,v in evidence.items()])

    def finish(self,scope_id,run,history):
        stats=Evidence()
        for info in history:
            stats.sample(info.get('矿场数'),info.get('矿车数'),info.get('电力余量'))
        self.save(scope_id,run,stats.outcomes)

    def recall(self,scope_id,run,info,excluded=()):
        needs=[]
        if info.get('采矿风险'):
            needs.append(('miner','同条件曾有矿场无车局数','随后重新观察到矿车局数'))
        if info.get('电力余量',0)<0:
            needs.append(('power','同条件曾缺电局数','随后恢复供电局数'))
        if info.get('近600帧出厂失败次数'):
            needs.append(('exit','同条件曾出厂失败局数','随后观察到新增部队局数'))
        result=[]
        for k,key,label in needs:
            matches=self.db.execute('SELECT run,recovered FROM evidence '
                'WHERE scope=? AND run<>? AND category=?',(scope_id,run,k))
            rows=[value for source,value in matches if source not in excluded]
            n,restored=len(rows),sum(rows)
            if n:
                result.append({key:n,label:restored})
        return result

    def close(self):
        self.db.close()

def open_memory(wd):
    """Bounded or hidden trials and unidentifiable maps never affect the regular store."""
    try:
        identity=scope(wd)
        from settings_mo import read as options
        if not options()['cross'] or (wd/'trial').is_file():
            return identity,Experience(),False
        path=Path(__file__).resolve().parent/'bot-memory.sqlite3'
        return identity,Experience(path),True
    except (OSError,configparser.Error,sqlite3.Error,ValueError):
        return 'temporary',Experience(),False

class Evidence:
    def __init__(self):
        self.outcomes={}

    def sample(self,docks,miners,power,failed=False,new_mobile=False):
        if docks and miners==0:
            self.outcomes.setdefault('miner',False)
        if 'miner' in self.outcomes and miners:
            self.outcomes['miner']=True
        if power is not None:
            if power<0:
                self.outcomes.setdefault('power',False)
            elif 'power' in self.outcomes:
                self.outcomes['power']=True
        if failed:
            self.outcomes.setdefault('exit',False)
        elif new_mobile and 'exit' in self.outcomes:
            self.outcomes['exit']=True

class ActionHistory:
    """One seat, one match. Counts are evidence, never instructions to repeat."""
    def __init__(self):
        self.orders=Counter()
        self.products=Counter()
        self.placements=Counter()
        self.seen=set()
        self.new=Counter()
        self.started=False

    def observe(self,own):
        for obj in own:
            uid=obj['id']
            if self.started and uid not in self.seen:
                self.new[obj['type']]+=1
            self.seen.add(uid)
        self.started=True

    def receive(self,orders,receipt):
        # Called once when the driver consumes a matching pending batch.
        for order,status in zip(orders,receipt.get('statuses',[])):
            if status!='Ok':
                continue
            op=order['op']
            if op=='queue':
                self.products[order['product']]+=1
            elif op=='place':
                self.placements[order['product']]+=1
            else:
                self.orders[op]+=1

    def summary(self):
        return {k:dict(v) for k,v in (
            ('排产受理件数',self.products),('放置受理次数',self.placements),
            ('其他指令受理次数',self.orders),('开局后新见己方对象数',self.new)) if v}


class Battle:
    """Consume every observed frame, including time waiting on the model."""
    def __init__(self):
        self.stats=Evidence()
        self.actions=ActionHistory()
        self.previous={}
        self.hits=deque(maxlen=320)
        self.last_alarm={}
        self.alerts={}
        self.last_counts=None
        self.sortie=None

    def wave(self,s,wave,changes):
        self.sortie,review=update_sortie(self.sortie,s,wave,changes)
        return review

    def sample(self,s,own,events):
        frame=s['frame']
        self.actions.observe(own)
        by_id={u['id']:u for u in own}
        counts=Counter(u['type'] for u in own if not u.get('constructing'))
        docks=sum(counts[k] for k in DOCKS)
        miners=sum(counts[k] for k in MINERS)
        power=s['power'][0]-s['power'][1]
        buildings=sum(u['kind']==3 for u in own)
        mobile=len(own)-buildings
        current=dict(miner=miners,power=power,building=buildings,combat=mobile)
        failures=False
        alarms=set()
        for e in events:
            if e['kind']=='refused' and e.get('value')==27 and e.get('value2')==7:
                failures=True
            if e['kind'] not in ('damage','killed'):
                continue
            unit=by_id.get(e.get('unit')) or self.previous.get(e.get('unit'))
            if not unit:
                continue
            # Special powers spawn short-lived objects that take periodic
            # ownerless damage. Their timers must not simulate a base siege.
            temporary=unit['type'] in ('YAVISN','YABALL')
            if temporary and e.get('other') is None and (
                    e['kind']=='killed' or 0<(e.get('value') or 0)<=3):
                continue
            x,y=unit['cell']
            self.hits.append((e['frame'],(x//12*12+6,y//12*12+6),unit['id']))
            if unit['kind']==3 and not temporary:
                alarms.add('己方建筑遇袭')
        if self.last_counts:
            if self.last_counts['miner'] and not miners and docks:
                alarms.add('矿车已不在场')
            if self.last_counts['power']>=0 and power<0:
                alarms.add('转为缺电')
        added=any(i not in self.previous and u['kind']!=3 for i,u in by_id.items())
        self.stats.sample(docks,miners,power,failures,added)
        self.previous=by_id
        self.last_counts=current
        urgent=False
        for label in sorted(alarms):
            self.alerts[label]=frame
            if frame-self.last_alarm.get(label,-1000)>=600:
                self.last_alarm[label]=frame
                urgent=True
        return current,urgent

    def describe(self,frame):
        zones={}
        for t,cell,uid in self.hits:
            if 0<=frame-t<=5400:
                last,units=zones.setdefault(cell,(t,set()))
                units.add(uid)
                zones[cell]=(max(t,last),units)
        rows=sorted(([last,list(cell),len(units)] for cell,(last,units) in zones.items()),reverse=True)
        return rows[:4],[[t,k] for k,t in self.alerts.items() if 0<=frame-t<=600]
