"""Prepare private runtime files. Never open the source for writing."""
from pathlib import Path
from settings_mo import ROOT,read,verify_private
import hashlib,json,os,re,shutil,stat,sys

CLIENT=ROOT/'Client'
TOOLS=ROOT/'Tools'
PROFILES=(ROOT/'Vera',ROOT/'AI/Profile')
REG=b'RegistryInstallPath=Westwood\\Mental Omega VERA Portable'

def check(ok,msg):
    if not ok:
        raise ValueError(msg)

def no_link(path):
    check(not path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,'不允许链接 '+str(path))

def copy(src,dst):
    no_link(src)
    if src.is_dir():
        dst.mkdir(parents=True,exist_ok=True)
        for item in src.iterdir():
            copy(item,dst/item.name)
    else:
        dst.parent.mkdir(parents=True,exist_ok=True)
        with src.open('rb') as raw,dst.open('xb') as out:
            shutil.copyfileobj(raw,out,1024*1024)

def init(opt):
    src=opt['source']
    check(src is not None and src.is_dir(),'请在 Launcher.ini 中设置有效的 SourceDir')
    no_link(src)
    targets=[CLIENT,*[f/'Mods/MO336' for f in PROFILES]]
    for dst in targets:
        verify_private(dst)
        check(not dst.exists(),'已存在独立副本，不会覆盖 '+str(dst))
    check(b'Version=3.3.6' in (src/'version').read_bytes()[:80],'需要心灵终结 3.3.6')
    manifest=json.loads((TOOLS/'source.json').read_text(encoding='utf8'))
    stage=verify_private(ROOT/'.preparing')
    check(not stage.exists(),'导入暂存目录已存在，请将其改名后重试')
    client=stage/'Client'
    mod=stage/'MO336'
    for name,digest in manifest.items():
        f=src/name
        check(f.resolve().is_relative_to(src) and (client/name).resolve().is_relative_to(client),'来源文件越界')
        no_link(f)
        if digest:
            with f.open('rb') as fp:
                check(hashlib.file_digest(fp,'sha256').hexdigest()==digest,'原版文件与官网 3.3.6 不符 '+name)
    stage.mkdir()
    for name in manifest:
        copy(src/name,client/name)
        if Path(name).parts[0].lower() in ('resources','mapsmo','ini') or re.fullmatch(r'(expandmo\d\d|mapsmo03|movmo03|multimo)\.mix|Ares\.dll(\.inj)?|cncnet5(mo)?\.dll',name,re.I):
            copy(client/name,mod/name)
    copy(mod,stage/'ai-mod')
    if opt['import_saves'] and (src/'Saved Games').is_dir():
        copy(src/'Saved Games',client/'Saved Games')
    for n in ('Client','Saved Games','Screenshots','debug','Maps/Custom'):
        (client/n).mkdir(parents=True,exist_ok=True)
    if opt['import_settings']:
        for n in ('KeyboardMD.ini','ddraw.ini','Client/SkirmishSettings.ini'):
            if (src/n).is_file() and not (client/n).exists():
                copy(src/n,client/n)
    else:
        shutil.copyfile(TOOLS/'Defaults/RA2MO.ini',client/'RA2MO.ini')
    # Only replace freshly staged files. The original never receives a write handle.
    for p in (TOOLS/'Template').rglob('*'):
        if p.is_file():
            dst=client/p.relative_to(TOOLS/'Template')
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(p,dst)
    prefs=client/'RA2MO.ini'
    data=prefs.read_bytes()
    for option in (b'CheckforUpdates',b'WriteInstallationPathToRegistry'):
        data=re.sub(rb'(?im)^'+option+rb'=[^\r\n]*',option+b'=False',data)
    data=re.sub(rb'(?im)^ClientVolume=8(?:\.0+)?[ \t]*(?=\r?$)',b'ClientVolume=0.8',data)
    prefs.write_bytes(data)
    for srcpart,dst in zip([client,mod,stage/'ai-mod'],targets):
        dst.parent.mkdir(parents=True,exist_ok=True)
        srcpart.rename(dst)
    stage.rmdir()

def atomic(p,text):
    verify_private(p)
    tmp=verify_private(p.with_suffix('.new'))
    with tmp.open('x',encoding='utf8',newline='\n') as f:
        f.write(text)
    tmp.replace(p)

def sync_profile(folder,opt):
    verify_private(folder)
    path=folder/'VERA.INI'
    verify_private(path)
    from configparser import ConfigParser
    cfg=ConfigParser(interpolation=None,strict=False)
    cfg.optionxform=str
    if path.exists():
        cfg.read(path,encoding='utf-8-sig')
    for k in ('Paths','VERA','Video','Options'):
        if not cfg.has_section(k):
            cfg.add_section(k)
    cfg['Paths']['GameDir']=os.path.relpath(CLIENT,folder)
    cfg['Paths']['ImportSettings']='no'
    cfg['VERA'].update(RenderGPU=opt['gpu'],Language=opt['language'],**opt['modules'])
    cfg['Video'].update(ScreenWidth=str(opt['sw']),ScreenHeight=str(opt['sh']))
    cfg['Options']['DetailLevel']=str(opt['detail'])
    from io import StringIO
    buf=StringIO()
    cfg.write(buf,space_around_delimiters=False)
    atomic(path,buf.getvalue())

def guard():
    for path in (CLIENT,ROOT/'AI',ROOT/'AI/lobby',ROOT/'AI/memory',ROOT/'AI/runs',ROOT/'engine.log',
                 ROOT/'AI/launcher.log',ROOT/'AI/bot-memory.sqlite3',ROOT/'AI/memory/teammate.sqlite3',
                 CLIENT/'Resources/ClientDefinitions.ini',CLIENT/'MentalOmegaClient.exe',CLIENT/'MOEngine.exe',
                 *PROFILES):
        verify_private(path)
    for root in (CLIENT,ROOT/'AI/lobby',ROOT/'AI/memory',*PROFILES):
        if not root.exists():
            continue
        for d,dirs,files in os.walk(root,onerror=lambda error: (_ for _ in ()).throw(error)):
            for name in dirs+files:
                file=Path(d)/name
                st=file.lstat()
                check(not st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,'存在链接 '+str(file))
                if root!=PROFILES[1] or not file.is_relative_to(root/'Mods'):
                    check(not stat.S_ISREG(st.st_mode) or st.st_nlink==1,'存在共享文件 '+str(file))
    defs=(CLIENT/'Resources/ClientDefinitions.ini').read_bytes().splitlines()
    check(REG in defs and b'GameLauncherExecutableName=MOEngine.exe' in defs,'副本启动设置无效')
    for file in ('Vera/vera20k.exe','Client/MentalOmegaClient.exe','Client/Resources/Binaries/ClientCore.dll','Client/MOEngine.exe',
                 'AI/bin/vera20k-bot-layout.exe','AI/bin/vera20k-bot-rules.exe','AI/launch.py',
                 'AI/defense_layout.py','AI/build_policy.py','AI/upgrade_slots.py',
                 'AI/dialog_lane.py','AI/chat_intel.py','AI/chat_store.py','AI/chat_compact.py',
                 'AI/player_priority.py','AI/player_intent.py','AI/base_route.py',
                 'AI/raid_intent.py','AI/raid_assets.py','AI/raid_target.py','AI/raid_task.py',
                 'AI/assault.py','AI/assault_roster.py','AI/super_build.py',
                 'AI/traffic.py','AI/factory_space.py','AI/perimeter_guard.py','AI/start_scout.py',
                 'AI/counterbattery.py','AI/ground_probe.py',
                 'AI/force_plan.py','AI/field_command.py','AI/strike_wave.py','AI/unit_roles.py','AI/mass_assault.py',
                 'AI/siege_supply.py','AI/siege_front.py',
                 'AI/wave_muster.py','AI/super_fire.py','AI/soviet_support.py','AI/scout_contact.py','AI/air_sortie.py',
                 'AI/battle_strategy.py','AI/high_ground.py','AI/cover_tactics.py',
                 'AI/area_combat.py','AI/front_intel.py','AI/expansion.py','AI/special_team.py',
                 'AI/support_tasks.py','AI/reactor_crew.py','AI/oil_claim.py','AI/urban_guard.py',
                 'AI/tank_posts.py','AI/base_readiness.py','AI/war_lessons.py','AI/field_care.py',
                 'AI/vehicle_crews.py','AI/capabilities.py','AI/operation_options.py','AI/column_route.py',
                 'Vera/Mods/MO336/expandmo99.mix','AI/Profile/Mods/MO336/expandmo99.mix'):
        check((ROOT/file).is_file(),'缺少文件 '+file)

def prepare(action):
    opt=read()
    if action=='init' or action=='start' and not CLIENT.exists():
        init(opt)
    guard()
    if action=='check':
        from check_portable import validate
        validate(opt)
        if opt['key_file']:
            check(Path(opt['key_file']).is_file(),'APIKeyFile 不存在，请检查路径或在无密钥模式下清空此项')
        print('配置检查通过。模型 '+opt['model']+'，地址 '+opt['base_url']+'，密钥文件'+('已指定' if opt['key_file'] else '未使用'))
        print('VERA '+opt['build']+'，渲染 GPU '+opt['gpu']+'，战略模式 '+opt['strategy_mode'])
        return
    for folder in PROFILES:
        sync_profile(folder,opt)
    print(opt['default_engine']+' '+str(int(opt['follow']))+' '+opt['build'])

if __name__=='__main__':
    try:
        if sys.argv[1:] not in (['start'],['init'],['sync'],['check']):
            raise ValueError('参数错误')
        prepare(sys.argv[1])
    except Exception as e:
        print('请检查 Launcher.ini 和独立副本。'+str(e))
        sys.exit(1)
