"""Offline, non-writing self-check. Neither the API nor the game is started."""
from pathlib import Path
import sys,os,configparser
from settings_mo import ROOT

def need(ok,why):
    if not ok: raise RuntimeError(why)

def validate(opt):
    from prepare import CLIENT,PROFILES
    for name in ['Runtime/Python/python312._pth','Runtime/Python/pythonw.exe','Runtime/Python/tcl/tcl8.6/init.tcl',
                 'Runtime/Python/tcl/tk8.6/tk.tcl','Client/gamemd.exe','Client/Blowfish.dll','Client/Binkw32.dll',
                 'Client/Syringe.exe','Client/ra2.mix','Client/ra2md.mix','Client/language.mix','Client/langmd.mix',
                 'Client/Resources/clientdx.exe','Client/Resources/clientogl.exe','Client/Resources/clientxna.exe',
                 'Client/Resources/Binaries/Windows/MonoGame.Framework.dll','Client/RA2MO.ini',
                 'Client/INI/BattleClient.ini','Client/INI/MentalOmegaMaps.ini',
                 'Client/MapsMO/Cooperative/coop_ala.map','Client/INI/Map Code/Co-Op Easy.ini',
                 'Vera/dxcompiler.dll','AI/bin/dxcompiler.dll','AI/bin/languages/vera20k.zh-CN.ini']:
        p=ROOT/name
        need(p.is_file() and p.stat().st_size>0,'缺少或损坏 '+name)
    for folder in (CLIENT,*(d/'Mods/MO336' for d in PROFILES)):
        for i in range(95,100):
            p=folder/f'expandmo{i}.mix'
            need(p.is_file() and p.stat().st_size>0,'缺少资源 '+str(p))
    need(b'Version=3.3.6' in (CLIENT/'version').read_bytes()[:80],'不是 3.3.6')
    need(sys.flags.isolated and all(Path(s).resolve().is_relative_to(ROOT) for s in sys.path),'请用内置 Python 运行')
    import tkinter,sqlite3,requests,httpx,bot_driver,launch,teammate_window,production,chat_compact,team_archive,commander,strategy_lane
    for module in (tkinter,sqlite3,requests,httpx,bot_driver,launch,teammate_window,production,chat_compact,team_archive,commander,strategy_lane):
        need(Path(module.__file__).resolve().is_relative_to(ROOT),'外部模块 '+module.__name__)
    if opt.get('vision'):
        import radar,spatial,vision_lane,map_page
        from PIL import Image,ImageFont
        for module in (radar,spatial,vision_lane,map_page,Image,ImageFont):
            need(Path(module.__file__).resolve().is_relative_to(ROOT),'外部地图模块 '+module.__name__)
        need(radar.png(Image.new('RGB',(2,2))).startswith(b'\x89PNG'),'无法生成战术图')
    need(tkinter.Tcl().eval('info patchlevel').startswith('8.'),'Tcl 库无法加载')
    need(commander.config()==opt,'AI 驱动与启动器未读取同一份配置')
    need(commander.ENDPOINT==opt['base_url'] and chat_compact.ENDPOINT==commander.ENDPOINT and strategy_lane.ENDPOINT==commander.ENDPOINT,'模型地址不一致')
    need(launch.engine_path('coop').is_file() and launch.engine_path('team').is_file(),'未找到 AI 引擎')
    need('GAPILE' in production.labels(),'无法读取建筑名称和生产规则')
    print('内置 Python、Tk、SQLite、网络库与 AI 模块正常。')
    options=CLIENT/'Resources/GameOptions.ini'
    for section,box,flag in [('SkirmishLobby','chkLocalAI','VeraLocalAI'),('MultiplayerGameLobby','chkLanLocalAI','VeraLanAI')]:
        key='CheckBoxes' if section=='SkirmishLobby' else 'LANCheckBoxes'
        need(box in launch.section(options,section).get(key,'').split(',') and launch.section(options,box).get('SpawnIniOption')==flag,'AI 入口错误 '+section)
    for d in PROFILES:
        rel=launch.section(d/'VERA.INI','Paths').get('GameDir','')
        need(not Path(rel).is_absolute() and (d/rel).resolve()==CLIENT,'引擎目录失效。请使用根目录启动程序重新同步。')
    print('客户端、模组资源、双引擎、遭遇战与启动配置正常。')
