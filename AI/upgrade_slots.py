"""MO upgrade capacity from owned VERA buildings, independent of the event window."""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import runpy
import struct


@lru_cache(maxsize=1)
def mo_rules():
    root=Path(__file__).resolve().parents[1]
    tool=root/'Tools'/'armor_audit.py'
    if not tool.is_file():
        tool=root/'armor_audit.py'
    try:
        return runpy.run_path(str(tool))['rules'](root/'Client')
    except (OSError,ValueError,KeyError,struct.error):
        return {}


@lru_cache(maxsize=1)
def upgrade_rules():
    rules=mo_rules()
    hosts={}
    for key,row in rules.items():
        host=row.get('powersupbuilding','')
        capacity=rules.get(host,{}).get('upgrades','')
        if host and capacity.isdigit() and int(capacity)>0:
            hosts[key.upper()]=(host.upper(),int(capacity))
    return hosts


class Slots:
    def __init__(self,s):
        self.rules=upgrade_rules()
        self.summary={}
        self.installed=Counter()
        sizes=dict(self.rules.values())
        for u in s['objects']:
            t=u['type']
            if u['side']!=0 or u['kind']!=3 or t not in sizes:
                continue
            if not u.get('constructing') and (u.get('hp') or 0)<=0:
                continue
            row=self.summary.setdefault(t,dict(已建=0,空槽=0,已安装={}))
            if u.get('constructing'):
                row['在建']=row.get('在建',0)+1
                continue
            parts=u.get('upgrades') or []
            row['已建']+=1
            row['空槽']+=max(0,sizes[t]-len(parts))
            for part in parts:
                self.installed[part]+=1
                row['已安装'][part]=row['已安装'].get(part,0)+1

    def blocked(self,product):
        if product not in self.rules:
            return None
        host,_=self.rules[product]
        row=self.summary.get(host,{})
        if row.get('空槽'):
            return None
        if row.get('在建'):
            return host+'正在建造'
        if not row.get('已建'):
            return '没有己方'+host
        return host+'升级槽已满'

    def stranded(self,f):
        # Only a finished attachment with an explicitly empty native host list
        # and corroborating ownership data qualifies for automated recovery.
        t=f.get('type')
        host=f.get('host_type')
        return (f.get('ready') and f.get('placement')=='upgrade' and f.get('sites')==[]
                and t in self.rules and self.rules[t][0]==host
                and not self.summary.get(host,{}).get('在建') and self.blocked(t))
