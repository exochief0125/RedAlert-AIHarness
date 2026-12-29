"""The player specifies an objective. Only the seat resolves IDs, costs and legal targets."""
from dataclasses import dataclass
import re

from player_intent import destination
from raid_assets import CARRIERS

KINDS = {'yard':'建造厂','factory':'战车工厂','power':'电厂','barracks':'兵营',
         'refinery':'矿场','oil':'油井','tech':'实验室','drop':'送达'}
NAMES = {'factory':'战车工厂|战车厂|重工|车厂','power':'核电站|发电厂|电厂',
         'barracks':'兵营','refinery':'矿场|矿厂|精炼厂','oil':'油井|油田',
         'tech':'实验室|高科','yard':'建造[厂场]|建造中心|基地(?!车)|老家|主楼|大本|主家|主基|大楼'}
CAR = re.compile(r'运输|防空车|防空履带|半履带|运兵|装甲车|小车|步战车|上车|下车|装车|坐车|乘车|搭车|偷车|车送|车带|用车|开车|HTK|IFV')
PERSON = re.compile(r'工程师?|工兵|技师|[SYF]?ENGINEER')
CAPTURE = re.compile(r'偷|占|夺|抢|拿下|接管|拿到手|据为己有|搞到手|变成我们的')
NEG = re.compile(r'不用|别再|先别|不要再|取消|撤回|撤销|放弃|停止|终止|作罢|算了|别去|别偷|不偷|不去|停下')
QUESTION = re.compile(r'为什么|如何|怎么|进度|多少|有没有|还记得|之前|说过|什么|已经|上次|刚才|假设|如果|例如|比如|是不是|[？?吗呢]|能不能|能否')
HINT = re.compile(r'^(?:你)?(?:能不能|能否|可以|能)(?=帮|给|派|去|来|用|出|把|让|先)(.+?)(?:吗|么)?[?？]*$')


@dataclass(frozen=True)
class Plan:
    kind: str
    region: tuple = ()
    preferred: str = ''
    ride: bool = True
    back: bool = True


def _command(text):
    t = HINT.sub(r'\1',re.sub(r'\s+','',text.upper())).strip('！!。')
    control = re.sub(r'(?:不必|不用|不要|别)(?:回家|回来|返程|坐车|用车|开车|撤回)','',t)
    if (not t or NEG.search(control) or QUESTION.search(t) or re.search(
            r'没让|不是让|没有让|别派|别用|别送|别抢|别占|不让|不准|不想|不需要|偷我|抢我|占我|接近我|(?:他|对面|敌方|敌军|敌人|对方)(?:又|要|在|正)?(?:派|出|用|来|准备)',control) or
            re.search('别让|别把|不要|不许|禁止|我来|我自己|我会|防止|当心|小心|提防|防备|防偷|敌人来|来偷我|敌人偷|偷我们|偷我家|他来|“|”|「|」',control)):
        return ''
    return t


def withdraw(text):
    return bool(NEG.search(text) and not QUESTION.search(text) and
                not re.search(r'别取消|不要取消|不用取消|不用回|不用撤|不用坐车|不用开车|不用车',text) and
                re.search(r'偷|工程|任务|命令|行动|计划|运输|夺|占|^撤回|^取消[！!。]?$|^算了|^停下',text))


def interpret(text,memo=''):
    t = _command(text)
    if not t:
        return None
    crew = PERSON.search(t)
    car = CAR.search(t) or any(x in t for x in CARRIERS)
    take = bool(CAPTURE.search(t))
    where = destination(t)
    kind = next((k for k,r in NAMES.items() if re.search(r,t)),None)
    preferred = next((x for x in sorted(CARRIERS,key=len,reverse=True) if x in t),'')
    if not preferred and re.search('防空|半履带|HTK',t):
        preferred = 'HTK'
    ride = not bool(re.search(r'走路|步行|徒步|不(?:要|用)?(?:坐车|用车|开车)|别坐车',t))
    back = not bool(re.search(r'留[在下]|就地待命|原地待命|不(?:用|必|要)?(?:回家|回来|返程|撤回)|别回',t))
    if memo:
        # A semantic handoff can fill in common paraphrases. Never take an
        # arbitrary ID, command list, or coordinate from generated prose.
        fields = [f.strip(' 。.') for f in memo.split('|')]
        if len(fields)!=5 or fields[0]!='工程行动':
            return None
        _,goal,mode,ret,area = fields
        parsed = next((k for k,v in KINDS.items() if v==goal),None)
        if (not parsed or mode not in ('步行','乘车','防空车') or ret not in ('返家','留守')
                or kind and kind!=parsed or not (crew or car or take)
                or not re.search(r'去|让|帮|你|给|派|出|来|用|开|带|送|抢|偷|占|拿下|搞|把|整',t)):
            return None
        if parsed=='drop' and not where or parsed!='drop' and not take and not (crew and re.search('对面|敌|他们',t)):
            return None
        if area!='就近' and destination(area) and where and destination(area)!=where:
            return None
        return Plan(parsed,where,preferred or ('HTK' if mode=='防空车' else ''),
                    ride and (mode!='步行' or bool(car)),back and (ret!='留守' or '回' in t))
    if ('偷家' in t or re.fullmatch(r'(?:给我|帮我|来|来个|先|派|出|搞|搞个|整|整一辆|造|造个|出个|一辆|一台|快|准备)*偷车(?:去|吧|战术)?',t)):
        kind = 'yard'
    if not kind and crew and where and not take and re.search('送|载|带|运到|下车|接送',t):
        kind = 'drop'
    if not kind or not (take or kind=='drop'):
        return None
    if not (crew or car or '偷' in t or kind=='oil' and re.search('占领|去占|抢占|拿下',t)):
        return None
    if re.search('打掉|摧毁|炸掉|炸了|爆破|毁掉',t):
        return None
    if kind=='oil' and not car:
        ride = False
    return Plan(kind,where,preferred,ride,back)
