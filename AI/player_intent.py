"""Recognize explicit player production requests. Never infer a cancel-all from a model reply."""
from dataclasses import dataclass, replace
import re

from bot_rules import STRUCTURES, lane
from mission_intel import MCVS
from production import labels, title, single


# Names used in speech but absent from the localized UI. These are not
# unlock rules: the current seat's buildable list still authorizes each order.
SPY_NAMES = ('间谍','渗透兵','特工')
SPY_TYPES = ('SPY','SBTR','INTRUDER','CLAIR')
_OTHER_SPY = re.compile(r'(?:防|反|抓|杀|敌方|敌人|对面)间谍|间谍(?:卫星|飞机|机|车)')
ALIASES = {
    'ZEP': ('基洛夫飞艇', '基洛夫空艇', '基洛夫', '基罗夫', '基劳夫', 'KIROV'),
    'APOC': ('灾厄',),
    'DESO': ('辐射兵',),
    'DESOR': ('辐射兵',),  # Chinese subfaction replaces DESO with the Eradicator.
    'BURA': ('布拉提诺',),
    'SPY': SPY_NAMES,
    'SBTR': SPY_NAMES + ('破坏者',),
    'INTRUDER': SPY_NAMES + ('渗透者',),
    'CLAIR': SPY_NAMES + ('千里眼机器人','千里眼'),
    'ADOG': ('军犬','警犬'),
    'DOG': ('军犬','警犬'),
    'YDOG': ('军犬','警犬'),
}


def names(code):
    label = title(code).split('·')[0].upper()
    return {n for n in (code, label, *ALIASES.get(code, ())) if len(n)>=2}


def mentions(text, code, offers=(), *, briefing=False):
    raw = text.upper()
    text = re.sub(r'\s+', '', raw)
    if code in SPY_TYPES:
        text = _OTHER_SPY.sub(' ',text)
    for n in names(code):
        if n.isascii():
            if re.search(r'(?<![A-Z0-9_])'+re.escape(n)+r'(?![A-Z0-9_])', raw):
                return True
        elif n in text:
            # An alias shared by faction variants denotes the live offer only.
            if (not briefing or code not in offers) and n in ALIASES.get(code,()) and any(
                    t!=code and n in ALIASES.get(t,()) for t in offers):
                continue
            return True
    return False


def referenced_products(text, s):
    """Only the player's current words select a new topic, never an old queue."""
    if not text:
        return []
    offers = {a['type'] for a in s.get('buildable') or ()}
    known = {u['type'] for u in s.get('objects',()) if u.get('side')==0 and u.get('hp',0)>0}
    known.update(f['type'] for f in s.get('factories',{}).values() if f.get('type'))
    known.update(t for f in s.get('commitments') or () for t,_ in f.get('tail',()))
    candidates = offers | known | set(ALIASES)
    candidates.update(t for t in re.findall(r'[A-Z][A-Z0-9_]+', text.upper()) if title(t))
    matches = {t for t in candidates if mentions(text,t,offers,briefing=True)}
    # An unavailable unit still changes the subject. The UI dictionary can
    # identify a unique name, but must never authorize an order or unlock.
    if not matches:
        by_name = {}
        for code,(label,_,level) in labels().items():
            if label and len(label)>=2 and label in text and level and level<=10 and code not in candidates:
                by_name.setdefault(label,[]).append(code)
        matches.update(ids[0] for ids in by_name.values() if len(ids)==1)
    # A captured second tech tree may offer more than one variant. Keep both,
    # but don't turn a generic question into a made-up production order.
    if matches.issuperset(SPY_TYPES) and not offers.intersection(SPY_TYPES):
        seen = known.intersection(SPY_TYPES)
        if seen:
            matches.difference_update(set(SPY_TYPES)-seen)
    return sorted(matches)


def topic(products):
    if products and all(t in SPY_TYPES for t in products):
        return '间谍'
    if products==['ZEP']:
        return '基洛夫'
    return '、'.join(products[:5])


def explicit_focus(text,s):
    return topic(referenced_products(text,s))


@dataclass(frozen=True)
class Request:
    product: str
    line: str
    count: int = 1
    target: tuple = ()
    clear: bool = False
    deploy: bool = True


BASE = r'(?:基地车?|(?:机动)?建设车|建造车|分矿基地|分基地|[ASYF]?MCV|PCV)'
MAKE = r'(?:造|生产|出|建造|建|补|开|起|下单|排产|来|做)'
COUNT = r'(\d{1,3}|[一二两三四五六七八九十]+)?(?:个|辆|台|座|名|架|艘|条)?'
ASK = re.compile(r'为什么|怎么|有没|是否|多少|是不是|[吗么嘛呢？?]|进度|多久|造完了|造好了|谁|什么|能否|何时|在哪|能不能|可不可以|是不是|假如|如果|比如|上次|之前说|刚才说|我说过|我问|能不能告诉')
STOP = re.compile(r'^(?:你|先|给我|现在|那|行了|暂时|请|把|这个|刚才的|原来的|上个)*(?:撤销|停止|取消|终止|不再|不用|别|不要|算了|不造了|停下|停掉)')
ALL = re.compile(r'(?:全|统统|都).{0,10}(?:取消|清空|撤销)|(?:取消|清空|撤销).{0,6}(?:全部|所有|全队列)')
LOCATIONS = {'左上':(20,20),'右上':(80,20),'左下':(20,80),'右下':(80,80),
             '左边':(20,50),'右边':(80,50),'上边':(50,20),'下边':(50,80),
             '中间':(50,50),'中央':(50,50),'中心':(50,50),'中部':(50,50),
             '中路':(50,50),'拉中':(50,50),'去中':(50,50),'到中':(50,50),'往中':(50,50)}


def amount(n):
    if not n:
        return 0
    if n.isdecimal():
        return int(n)
    d = {c:i for i,c in enumerate('零一二三四五六七八九')}
    d['两'] = 2
    a,sep,b = n.partition('十')
    return 10*d.get(a,1)+d.get(b,0) if sep else d.get(a,0)


def destination(text):
    pos = re.search(r'(?:到|往|坐标|去|在|\[|（|\()(\d{1,3})%?[,，、](\d{1,3})',text)
    if pos and all(int(n)<=100 for n in pos.groups()):
        return tuple(map(int,pos.groups()))
    return next((xy for word,xy in LOCATIONS.items() if word in text),())


def parse(text,s,active=None):
    t = re.sub(r'\s+','',text.upper()).strip('。！!')
    # Direct polite requests are distinct from progress or hypothetical questions.
    t = re.sub(r'^(?:你)?(?:能不能|能否|可不可以|能|可以)(?=(?:先|帮我|给我|马上|现在就|优先))(.+?)(?:吗|么)?[?？]*$',r'\1',t)
    if not t or ASK.search(t) or re.search('“|”|「|」|假设|说的是|举例|刚刚|我没让|没有让|没叫|没说|不是让|我来造|我自己',t):
        return None
    move_only = bool(re.search(r'(?:别|不|不要|不用|暂缓)展开|只移动',t))
    clauses = re.split(r'[，,。!！；;]|然后|接着',re.sub(r'(?:先|暂时)?(?:别|不|不要|不用|暂缓)展开','',t))
    # Treat each clause independently: “别造坦克，先造基地车” is an order;
    # “别把所有兵都取消” and “为什么没造” must never flush a factory.
    neg = re.compile(r'别|不再|不要|不用|不造|不出|不生产|不可|不能|禁止|不许|不准|停止|暂停|撤销|放弃|不必|取消不了')
    if re.search(r'(?:别|不要|不用|不必).{0,6}(?:取消|撤销|停止|放弃)',t) and not any(re.search(MAKE+COUNT+BASE,c) and not neg.search(c) for c in clauses):
        return None
    parts = [c for c in clauses if not neg.search(c) and not re.search(r'取消(?:了)?(?:生产|建造|造|出|拉|展开)',c)]
    positive = '，'.join(parts)
    clear = any(ALL.search(c) for c in parts)
    if active and active.product and re.search(r'取消其[他它]|其[他它].{0,4}取消',positive):
        clear = True
        if not re.search(MAKE+COUNT+BASE,positive):
            return replace(active,clear=True)
    target = destination(positive)
    if re.search(r'(?:离|回|从|撤出|拉出|移出|开出|驶出|防守|保护|支援|守住|敌方|敌人|我的|我家)基地(?!车)|基地(?:里|旁|的|附近|防|门)',positive):
        target = ()
    base = any(re.search(BASE,c) and re.search(r'拉|搬|移|开到|派|送|发展|扩张|展开|部署|前往|转移|运到|去|放|拖',c)
               for c in parts) and target
    product = any(not re.search('(?:拉|移|撤|开|驶|离)出基地',c) and re.search(MAKE+r'(?:一个新的|新|一台新|一个新)?'+COUNT+r'(?:主|副|新|移动|盟军|苏联|尤里|厄普西隆|焚风)?'+BASE+
                            r'(?!防|周|附|里|旁|的|内|外|上|下|门|车间)',c) for c in parts)
    if target and re.search(r'开分矿|分基地|建分家|开分家|分个家|开二基|抢分矿',positive):
        base = True
    if active and active.product=='MCV' and move_only and not positive:
        return replace(active,deploy=False,clear=clear)
    if product or base or (active and active.product=='MCV' and target and re.search(r'拉|改去|开到|改到|移到|改成|改为|换到|发往|^去|^往',positive)):
        if not target and active and active.product=='MCV':
            target = active.target
        return Request('MCV','Vehicle',target=target,clear=clear,deploy=not move_only)
    if any(re.search(MAKE,c) for c in parts):
        # Resolve only unambiguous names on this seat, longest first.
        choices = {}
        for spec in s.get('buildable',()):
            code = spec['type']
            if code in MCVS or code=='XPCV':
                continue
            for name in names(code):
                choices.setdefault(name,set()).add((code,lane(spec)))
        for c in parts:
            # Reports, availability questions and dispatching existing troops
            # must never preempt a serial production queue.
            if re.search(r'^(?:对面|对手|敌[人方军])|^我(?:来|自己)?(?:出|造|生产)|为啥|几架|几辆|解锁了没',c):
                continue
            for name in sorted(choices,key=len,reverse=True):
                m = re.search(r'(?<![能可没派调放拉])(?<!可以)'+MAKE+r'(?:一批|一组|些|点)?'+COUNT+re.escape(name)+r'(?![A-Z0-9_])',c)
                if m and len(choices[name])==1 and not (name in SPY_NAMES and _OTHER_SPY.match(c,m.end()-len(name))):
                    code,line = next(iter(choices[name]))
                    n = amount(m[1]) if m[1] else (1 if single(code) or line in STRUCTURES else 5)
                    if 0<n<=100 and (line not in STRUCTURES or n==1):
                        return Request(code,line,n,clear=clear)
    if clear:
        return Request('','',clear=True)
    if active and not re.search(r'别.{0,6}取消|不要.{0,6}取消|别.{0,6}拉|不.{0,4}展开',t) and (
            STOP.search(t) and re.search(r'任务|命令|指令|计划|造了|生产了|算了|撤销|^取消$|^不用了$|^停下$|^停掉$',t)
            or re.search(r'取消|停止|别|不造|不要|不用|放弃|不再',t) and (
                active.product=='MCV' and re.search(BASE,t) or active.product and
                mentions(t,active.product))):
        return Request('',active.line)
    return None
