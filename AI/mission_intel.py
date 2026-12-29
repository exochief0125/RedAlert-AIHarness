"""Bounded per-match memory of HUD messages and observed seat assets. Never issues orders."""
from collections import OrderedDict
import re

# Only interpret explicit HUD text. Unknown text is retained as a recent notice.
GOAL = re.compile(r'(?:任务)?目标\s*(?:第\s*)?([一二三四五六七八九十\d]+)|\bobjective\s*#?\s*(\d+)', re.I)
DONE = re.compile(r'^(?:已?完成|已?达成|已?取消|失败|complete[d]?|cancelled|failed)(?:[！!。.\s：:]|$)',re.I)
BASE = re.compile(r'(?:建[立造设](?!车)|部署|展开).{0,12}(?:基地|建设车|建造厂)|(?:建设车|基地车).{0,10}(?:部署|展开)|\b(?:set up|establish|build|deploy)\b.{0,22}\b(?:base|mcv)\b',re.I)
VEHICLE = re.compile(r'建设车|基地车|\bmcv\b',re.I)
ARRIVED = re.compile(r'已.{0,3}(?:到达|抵达)|抵达了|arrived',re.I)
NUMBER = dict(zip('一二三四五六七八九十',map(str,range(1,11))))
NO_MCV = '此前的基地车已不在己方可控列表'
MCVS = {'AMCV':'盟军基地车','SMCV':'苏联基地车','PCV':'厄普西隆基地车','YMCV':'基地车','FMCV':'焚风基地车'}
YARDS = {'GACNST','NACNST','YACNST','FACNST'}


def is_mcv(u):
    cap=u.get('deployment') or {}
    return u['kind']==1 and (cap.get('yard') or cap.get('into') in YARDS or u['type'] in MCVS)


def base_assets(s,own,opts):
    """Report eligibility from the same Options as the order validator."""
    yards=[u for u in own if u['kind']==3 and (u.get('yard') or u['type'] in YARDS)]
    vehicles=[]
    for u in own:
        if not is_mcv(u):
            continue
        uid=u['id']
        cap=u.get('deployment') or {}
        ready=uid in opts.deploy
        item=dict(ID=uid,型号=u['type'],名称=MCVS.get(u['type'],'基地车'),位置=u['cell'],
                  用途='展开为建造厂，提供建筑生产能力',可执行=['move','deploy'] if ready else ['move'])
        if cap.get('into'):
            item['展开产物']=cap['into']
        if uid in s.get('deploy_pending',()):
            item.update(状态='展开指令已提交，尚未观察到建造厂',可执行=[])
        elif u.get('moving') or u.get('destination'):
            item['状态']='移动中，停车后重新判断展开条件'
            if u.get('destination'):
                item['目的地']=u['destination']
        elif ready:
            item['状态']='已停稳，当前可原地展开'
        elif uid in opts.relocate:
            item['状态']='原地无法展开，需另选空地'
            item['空地参考坐标']=opts.relocate[uid]['移动参考位置'][:4]
        else:
            item['状态']='当前未提供展开操作'
        vehicles.append(item)
    return dict(己方建造厂数=len(yards),可用建造厂数=sum(not u.get('constructing') for u in yards),
                基地车=vehicles)


def keep(table, key, value, limit):
    table[key]=value
    table.move_to_end(key)
    if len(table)>limit:
        table.popitem(last=False)


class MissionIntel:
    """Each Harness owns exactly one of these. No map/trigger lookahead."""
    def __init__(self):
        self.seq=0
        self.goals=OrderedDict()
        self.stages=OrderedDict()
        self.recent=OrderedDict()
        self.timer=None
        self.mcv_ids=set()
        self.fresh=[]
        self.fragment=None

    def ingest(self,frame,key,text):
        text=' '.join(text.split())[:320]
        if not text:
            return
        # A sentence may be split over two adjacent HUD rows at the same frame.
        if self.fragment and self.fragment[0]==frame and self.fragment[1] in self.recent:
            prefix=self.fragment[1]
            self.recent.pop(prefix)
            text=(prefix+' '+text)[:400]
        self.fragment=None
        row=[frame,text]
        goal=GOAL.search(text)
        if goal:
            index=goal[1] or goal[2]
            index=NUMBER.get(index,index)
            if DONE.match(text[goal.end():].lstrip(' :：-')) or re.search(r'(?:已完成|取消|completed|failed)\s*$',text[:goal.start()],re.I):
                self.goals.pop(index,None)
            else:
                keep(self.goals,index,row,8)
                return
        elif re.match(r'^(?:任务目标|新目标|主要目标|次要目标|objective)\s*[:：]',text,re.I):
            keep(self.goals,key,row,8)
            return
        elif key!='timer_end' and BASE.search(text) and not re.search(r'敌人|敌方|敌军|enemy',text,re.I):
            keep(self.stages,'建基地',row,6)
            return
        elif VEHICLE.search(text) and ARRIVED.search(text) and not re.search(r'敌人|敌方|敌军|enemy',text,re.I):
            keep(self.stages,'基地车抵达',row,6)
            return
        elif re.search(r'请|必须|务必|需要|立即|保护|摧毁|占领|守住|护送|\b(?:must|protect|destroy|capture|escort)\b',text,re.I) and not re.match(r'^(警告|提示|warning|hint)',text,re.I):
            keep(self.stages,key,row,6)
            return
        ttl=900 if re.search(r'警告|危险|接近|warning|alert',text,re.I) else 1800
        keep(self.recent,text,(frame+ttl,row),10)
        if text.endswith(('了','的','在','，',',')):
            self.fragment=(frame,text)

    def sample(self,s,own):
        frame=s['frame']
        self.fresh=[]
        for msg in s.get('mission_messages',()):
            if msg['seq']<=self.seq or msg['frame']>frame:
                continue
            self.seq=msg['seq']
            self.fresh.append(msg)
            self.ingest(msg['frame'],msg['key'],msg['text'])
        timer=s.get('mission_timer')
        if timer and timer['frames']>0:
            self.timer=dict(内容=timer['text'] or '未命名倒计时',剩余游戏秒=timer.get('seconds',timer['frames']//15),
                            剩余帧=timer['frames'])
        else:
            if self.timer and timer and timer['frames']==0:
                self.ingest(frame,'timer_end','倒计时结束：'+self.timer['内容'])
            self.timer=None
        current={u['id'] for u in own if is_mcv(u)}
        changed=current!=self.mcv_ids
        self.mcv_ids=current
        if current:
            self.recent.pop(NO_MCV,None)
        # Do not infer success from a receipt, a disappearing vehicle, or an ally's yard.
        if any(u['kind']==3 and (u.get('yard') or u['type'] in YARDS)
               and not u.get('constructing') for u in own):
            self.stages.pop('建基地',None)
            self.recent.pop(NO_MCV,None)
            if not current:
                self.stages.pop('基地车抵达',None)
        if not current and changed and '基地车抵达' in self.stages:
            self.stages.pop('基地车抵达')
            self.ingest(frame,'no_mcv',NO_MCV)
        return bool(self.fresh) or changed

    def context(self,p):
        result={}
        if self.goals:
            result['目标公告']=list(self.goals.values())
        if self.stages:
            result['阶段提示']=list(self.stages.values())
        if self.timer:
            result['倒计时']=self.timer.copy()
        recent=[row for until,row in self.recent.values() if until>=p['帧']]
        if recent:
            result['近期消息']=recent[-5:]
        assets=p.get('基地资产')
        if assets and (assets['基地车'] or result or assets['己方建造厂数']):
            result['基地资产']=dict(assets)
            if not assets['基地车'] and not assets['己方建造厂数']:
                result['基地资产']['现状']='我方没有基地车，无法展开建造厂。可继续指挥部队和生产。'
        return result
