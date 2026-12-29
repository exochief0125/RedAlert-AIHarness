"""Bounded hidden tests only. Observe first, then test the seat's own orders."""
from pathlib import Path
import json,sys,time
from agent import by_side,read,record,send,report

def team_probe(wd):
    """Exercise the same permissions used for model output, with deliberate repeats."""
    from player_tools import Player,ready
    from bot_rules import Options,OutcomeTracker
    player=Player()
    tracker=OutcomeTracker()
    last=-64
    while not (wd/'closed').exists():
        time.sleep(.055)
        try:
            s=read(wd)
        except (OSError,ValueError):
            continue
        if not ready(s):
            continue
        for e in tracker.observe(s):
            record(wd,'outcomes',e)
        if s['frame']-last<48 or (wd/'orders.json').exists():
            continue
        last=s['frame']
        opts=Options(s)
        proposals=[]
        for u in by_side(s,0):
            if u['type'] in ('AMCV','GACNST'):
                proposals.append(dict(op='deploy',units=[u['id']]))
        f=s['factories'].get('Building',{})
        if f.get('ready') and f.get('sites'):
            proposals.append(dict(op='place',product=f['type'],cell=f['sites'][0]))
        proposals.append(dict(op='queue',product='GAPILE'))
        if opts.owned['GAPILE']:
            if not opts.owned['GAPOWR']:
                proposals.append(dict(op='queue',product='GAPOWR'))
            if report(s)['owned'].get('E1',0)<7 and 'Infantry' not in s['factories']:
                proposals.append(dict(op='queue',product='E1'))
        orders,errors,_=player.compile(s,s,proposals)
        record(wd,'probe',dict(frame=last,offered=opts.prompt(),requests=proposals,errors=errors,
                               submitted=orders,owned=report(s)['owned'],ack=s['ack']))
        if orders:
            tracker.issued(s,send(wd,s,orders,'team_probe'),orders)

def run(wd):
    if wd.name.startswith('team-'):
        return team_probe(wd)
    issued=False
    last=-1
    while not (wd/'closed').exists():
        time.sleep(.07)
        try:
            s=read(wd)
        except (OSError,json.JSONDecodeError):
            continue
        if s['frame']==last:
            continue
        last=s['frame']
        own=by_side(s,0)
        tanks=[o for o in own if o['type']=='ETNK']
        ally=by_side(s,1)
        record(wd,'probe',dict(frame=last,bot=s.get('bot'),tanks=[[u['id'],u['cell']] for u in tanks],
                owned=report(s)['owned'],ack=s['ack'],money=s['money'],queues=list(s['factories'])))
        if issued or last<600 or s['locked'] or not s.get('bot',{}).get('active'):
            continue
        if len(tanks)<2 or not ally:
            continue
        orders=[dict(op='move',units=[u['id'] for u in tanks[:2]],cell=[136,83]),
                dict(op='queue',product='GGI'),dict(op='stop',units=[ally[0]['id']])]
        send(wd,s,orders,'seat_probe')
        issued=True
if __name__=='__main__':
    run(Path(sys.argv[1]))
