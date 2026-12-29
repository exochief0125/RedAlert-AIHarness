"""Read-only options for one portable installation. No key material is stored here."""
from configparser import ConfigParser
from pathlib import Path
from urllib.parse import urlsplit
import re,stat
ROOT=Path(__file__).resolve().parents[1]
INI=ROOT/'Launcher.ini'

def path_at(root,value):
    path=Path(value.strip().strip('"'))
    if str(path).startswith(('\\\\','//')) or path.drive and not path.is_absolute():
        raise ValueError('请使用本地绝对路径或相对路径')
    return (root/path).resolve()

def url(value):
    addr=urlsplit(value)
    if (addr.scheme not in ('http','https') or addr.hostname not in ('127.0.0.1','localhost','::1')
        or addr.username is not None or addr.password is not None or addr.query or addr.fragment
        or not addr.port or not re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)*/?',addr.path)):
        raise ValueError('BaseURL 应为本机地址，含端口和可选 API 路径，例如 http://127.0.0.1:8000/v1')
    return value.rstrip('/')

def read(path=INI):
    ini=ConfigParser(interpolation=None)
    with path.open(encoding='utf-8-sig') as f:
        try:
            ini.read_file(f)
        except Exception as e:
            raise ValueError('Launcher.ini 格式错误，请检查重复配置、节名或等号') from None
    def val(section,name):
        v=ini.get(section,name).strip()
        if not v or any(ord(c)<32 for c in v):
            raise ValueError(f'[{section}] {name} 为空或含换行')
        return v
    def number(section,name,low,high,cast=int):
        raw=val(section,name)
        try:
            num=cast(raw)
            if low<=num<=high:
                return num
        except ValueError:
            pass
        raise ValueError(f'[{section}] {name} 应在 {low} 至 {high} 之间')
    def choice(section,name,values):
        value=val(section,name).lower()
        if value not in values:
            raise ValueError(f'[{section}] {name} 应为 '+', '.join(values))
        return value
    b=ini.getboolean
    def optional(name,default,low,high):
        return number('Vision',name,low,high) if ini.has_option('Vision',name) else default
    key=ini.get('LocalAI','APIKeyFile').strip().strip('"')
    raw=ini.get('MentalOmega','SourceDir').strip()
    source=path_at(path.parent,raw) if raw else None
    root=path.parent.resolve()
    if source and (root.is_relative_to(source) or source.is_relative_to(root)):
        raise ValueError('SourceDir 不能与独立版目录重叠，请指定外部原安装目录')
    opt=dict(source=source,import_saves=b('MentalOmega','ImportSaves'),import_settings=b('MentalOmega','ImportSettings'),
        default_engine=choice('General','DefaultEngine',('ask','native','vera')),
        base_url=url(val('LocalAI','BaseURL')),model=val('LocalAI','Model'),
        money_factor=number('LocalAI','MoneyMultiplier',1,10) if ini.has_option('LocalAI','MoneyMultiplier') else 1,
        key_file=str(path_at(root,key)) if key else '',
        check_strata_queue=b('LocalAI','CheckServerQueue'),
        context_window=number('LocalAI','ContextWindow',8192,2097152),
        timeout_seconds=number('LocalAI','RequestTimeout',1,3600,float),
        min_interval_seconds=number('Tactical','DecisionInterval',1,600,float),
        squad_micro=b('Tactical','SquadMicro',fallback=False),
        emergency=number('Tactical','EmergencyInterval',0,600,float),
        bot_timeout_seconds=number('Tactical','RequestTimeout',1,3600,float),
        bot_first_text_seconds=number('Tactical','FirstTokenTimeout',1,3600,float),
        output=number('Tactical','MaxOutputTokens',128,16384),
        strategy_mode=choice('Strategy','Mode',('advisory','shadow','off')),
        review=number('Strategy','ReviewInterval',5,3600,float),
        delay=number('Strategy','InitialDelay',0,3600,float),
        budget=number('Strategy','TimeBudget',1.6,60,float),
        margin=number('Strategy','SafetyMargin',.1,60,float),
        strategic_tokens=number('Strategy','MaxOutputTokens',64,8192),
        cross=b('Memory','CrossMatchMemory'),auto_review=b('Memory','AutoReview'),
        chat=number('Memory','ChatContextLimit',1000,200000),
        summary=number('Memory','SummaryTokenLimit',100,10000),
        keep=number('Memory','RecentChatTokens',100,150000),
        vision=b('Vision','Enabled',fallback=False),
        vision_images=b('Vision','ModelImages',fallback=True),
        vision_strategy=b('Vision','StrategyImages',fallback=True),
        vision_width=optional('ImageWidth',512,384,896),
        vision_interval=optional('TacticalInterval',60,0,3600),
        dense_map=b('Vision','DenseSurvey',fallback=True),
        overlay=b('Overlay','Enabled'),width=number('Overlay','Width',0,600),
        height=number('Overlay','Height',360,1400),hotkey=val('Overlay','Hotkey').upper(),
        build=choice('VERA','Build',('official','enhanced')),gpu=val('VERA','RenderGPU'),language=val('VERA','Language'),
        shared=b('VERA','SharedSight'),follow=b('VERA','FollowClientVideo'),
        sw=number('VERA','ScreenWidth',640,16384),sh=number('VERA','ScreenHeight',480,16384),
        detail=number('VERA','DetailLevel',0,2),
        modules={name:'On' if b('VERA',name) else 'Off' for name in ('Ares','Phobos','Kratos','NPatch')})
    if not re.fullmatch(r'CTRL\+F(?:[1-9]|1[0-2])',opt['hotkey']):
        raise ValueError('Hotkey 可用 Ctrl+F1 至 Ctrl+F12')
    if 0<opt['width']<200:
        raise ValueError('Width 需为 0 或 200 至 600')
    if opt['summary']+opt['keep']>=opt['chat'] or opt['chat']+opt['output']+2048>=opt['context_window']:
        raise ValueError('请检查聊天、摘要、近期聊天与上下文预算')
    return opt

def auth(cfg,key):
    if not cfg.get('key_file'):
        return {}
    return {'Authorization':'Bearer '+key(cfg)}

def verify_private(p,root=ROOT,allow_internal_links=False):
    p=Path(p)
    if not p.is_relative_to(root) or '..' in p.parts:
        raise ValueError('路径越界 '+str(p))
    for part in (p,*p.parents):
        if part.exists() or part.is_symlink() or part.is_junction():
            st=part.lstat()
            if st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('拒绝目录联接或链接 '+str(part))
            if not allow_internal_links and stat.S_ISREG(st.st_mode) and st.st_nlink>1:
                raise ValueError('拒绝向共享文件写入 '+str(part))
        if part==root:
            break
    return p
