"""Launch one isolated VERA match. No writes to the MO client or stock engine."""
from pathlib import Path
import argparse
from settings_mo import read as options
from urllib.parse import urlsplit
import hashlib
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
BRIDGE = ROOT.parent
PROFILE = ROOT / 'Profile'
MOD = PROFILE / 'Mods/MO336'


def section(path, name):
    active = False
    result = {}
    for line in path.read_text(encoding='utf-8-sig', errors='replace').splitlines():
        if line.startswith('['):
            active = line.partition(']')[0][1:].lower() == name.lower()
        elif active and '=' in line and not line.startswith(';'):
            k, _, v = line.partition('=')
            k, v = k.strip(), v.strip()
            result[k] = v.replace('@', '\n') if k in ('Briefing','LongDescription') else v
    return result


def overlay(original, overrides):
    # Preserve map data and repeated keys. Duplicate section headers hide map triggers.
    result=original.splitlines()
    section=None
    for raw in overrides.splitlines():
        line=raw.split(b';',1)[0].strip()
        if line.startswith(b'['):
            section=line.lower()
            if not any(x.strip().lower()==section for x in result):
                result.extend([b'',line])
        elif section and b'=' in line:
            key=line.split(b'=',1)[0].strip().lower()
            i=next(i for i,x in enumerate(result) if x.strip().lower()==section)+1
            while i<len(result) and not result[i].startswith(b'['):
                if result[i].split(b'=',1)[0].strip().lower()==key:
                    result[i]=line
                    break
                i+=1
            else:
                result.insert(i,line)
    return b'\r\n'.join(result)+b'\r\n'


# These maps recruit the native starting MCV (action 4). Their own scripts
# decide which start deploys or loses it. Other missions use transfers or
# reinforcements and must not receive an extra vehicle.
COOP_STARTING_MCV = frozenset(
    'mapsmo\\cooperative\\coop_' + name
    for name in ('ala', 'sneedle', 'slights', 'sthunder', 'srepen', 'emind', 'enecro')
)


def coop_start_options(ini, mission):
    if mission.casefold() not in COOP_STARTING_MCV:
        return ini
    # Change only the adapter's Settings key, never the players or UnitCount.
    lines = ini.splitlines(keepends=True)
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith('['):
            if start is not None:
                break
            if line.strip().casefold() == '[settings]':
                start = i + 1
        elif start is not None and line.partition('=')[0].strip().casefold() == 'bases':
            lines[i] = 'Bases=Yes\n'
            return ''.join(lines)
    if start is None:
        raise ValueError('合作房间缺少 Settings')
    lines.insert(start, 'Bases=Yes\n')
    return ''.join(lines)


def coop_transfers(data, mission):
    # These maps send both players' setup/cash transfers to start 0.
    # Match only verified trigger ids and the exact transfer opcode.
    transfers={
        r'mapsmo\cooperative\coop_ala': (b'01000002',b'01000010',b'01000016'),
        r'mapsmo\cooperative\coop_asarin': (b'01000002',b'01000028'),
    }
    for trigger in transfers.get(mission.lower(),()):
        prefix=trigger+b'='+ (b'2' if trigger==b'01000016' else b'1')+b',14,0,'
        data=data.replace(prefix+b'4475,',prefix+b'4476,',1)
    if mission.lower()==r'mapsmo\cooperative\coop_asarin':
        # P1 is Tanya. The two teams with the Warhawk and IFV loss tags
        # belong to P2. Otherwise B gets no playable unit and loses at start.
        for team, tag in [(b'01000021',b'01000129'),(b'01000031',b'01000131')]:
            pat=rb'(?m)^\['+team+rb'\]\r?\n[^\[]*'
            match=re.search(pat,data)
            if match and b'Tag='+tag in match.group().splitlines():
                group=match.group().replace(b'House=<Player @ A>',b'House=<Player @ B>',1)
                data=data[:match.start()]+group+data[match.end():]
    return data


def prepare(case, wd, speed, lobby=None):
    if lobby is not None:
        if case not in ('team','coop') or case=='coop' and not (lobby/'coop.txt').is_file():
            raise ValueError('缺少有效的房间任务信息')
        # Only consume the adapter's sanitized spawn, never the raw client INI.
        ini = (lobby/'spawn.ini').read_text(encoding='utf-8-sig')
        name = (lobby/'map-name.txt').read_text(encoding='utf-8-sig').strip()
        if case=='coop':
            mission, mode=(lobby/'coop.txt').read_text(encoding='utf-8-sig').splitlines()
            data=section(BRIDGE/'Client/INI/MentalOmegaMaps.ini',mission)
            if not mission.lower().startswith('mapsmo\\cooperative\\') or data.get('Description')!=name:
                raise ValueError('合作任务和简报不匹配')
            brief=dict(name=name,briefing=data['Briefing'],scenario=mission,difficulty=mode)
            ini = coop_start_options(ini, mission)
            # The client has already merged the selected difficulty and global map code.
            raw=(lobby/'spawnmap.ini').read_bytes()
            (wd/'spawnmap.ini').write_bytes(coop_transfers(raw,mission))
        else:
            shutil.copyfile(lobby/'spawnmap.ini', wd/'spawnmap.ini')
            brief=dict(name=name or '常规作战', briefing='你与人类玩家同队。保护盟军基地，侦察并消灭敌方。')
    else:
        ini, brief = preset(case, wd, speed)
    write_match(case, wd, ini, brief)


def preset(case, wd, speed):
    # Only the two developer scenarios consume an external test fixture.
    # Team and co-op construct their settings from the local game data below.
    if case in ('dawn', 'battle'):
        fixture = 'allied' if case == 'dawn' else 'battle'
        base = BRIDGE / 'Tools/Presets' / fixture
        if not (base/'spawn.ini').is_file():
            raise FileNotFoundError(f'{case} 需要自备开发测试预设 {base}/spawn.ini')
        ini = (base/'spawn.ini').read_text(encoding='utf-8-sig').replace('GameSpeed=2', f'GameSpeed={speed}')
    if case == 'dawn':
        data = section(BRIDGE/'Client/INI/BattleClient.ini', 'AREDDAWN')
        brief = dict(scenario=data['Scenario'], name=data['Description'], briefing=data['LongDescription'])
        if (ROOT/'dawn-briefing.json').is_file():
            brief=json.loads((ROOT/'dawn-briefing.json').read_bytes())
        ini = ini.replace('Human=1', 'Human=0').replace('Computer=1', 'Computer=2')
    elif case == 'battle':
        shutil.copyfile(base/'spawnmap.ini', wd/'spawnmap.ini')
        ini = ini.replace('Side=11','Side=0').replace('Color=30','Color=7')
        brief = dict(name='建造和生产测试', briefing='展开基地车，建立供电和兵营，训练步兵并防守基地。')
    else:
        mission = r'MapsMO\Cooperative\coop_ala'
        data = section(BRIDGE/'Client/INI/MentalOmegaMaps.ini', mission)
        brief = dict(name=data['Description'], briefing=data['Briefing'])
        map_data = (BRIDGE/'Client'/(mission+'.map')).read_bytes()
        code = (BRIDGE/'Client/INI/Map Code/Co-Op Easy.ini').read_bytes()
        map_data=coop_transfers(map_data, mission)
        (wd/'spawnmap.ini').write_bytes(overlay(map_data,code))
        ini = f"""[Settings]
Scenario=spawnmap.ini
Ares=On
Phobos=Off
GameSpeed={speed}
BuildOffAlly=True
Seed=123
Side=0
PlayerCount=1
AIPlayers=3
GameMode=1
SpecialHouseIsAlly=No
Name=Local
Credits=10000
TechLevel=10
ShortGame=False
Color=7
Bases=no
UnitCount=0
Superweapons=no
[HouseCountries]
Multi2=0
Multi3=4
Multi4=4
[HouseColors]
Multi2=23
Multi3=0
Multi4=6
[HouseHandicaps]
Multi2=2
Multi3=2
Multi4=2
[SpawnLocations]
Multi1=0
Multi2=1
Multi3=2
Multi4=3
[HouseTeams]
Multi1=0
Multi2=0
Multi3=1
Multi4=1
"""
    if case=='coop':
        ini = coop_start_options(ini, mission)
    if case=='team':
        brief=dict(name='双人同盟',briefing='与玩家结盟。展开基地、生产单位，防守并歼灭敌方部队。')
        shutil.copyfile(BRIDGE/'Client/MapsMO/Standard/alaskanoutback.map',wd/'spawnmap.ini')
        ini=ini.replace('Bases=no','Bases=yes').replace('UnitCount=0','UnitCount=5')
    return ini, brief


def write_match(case, wd, ini, brief):
    if case in ('coop','team'):
        # Same empty seat module as VERA's idle_bot test: (module (memory (export "memory") 1)).
        # It owns all four domains, with commands supplied by the offline host only.
        bot=bytes.fromhex('0061736d01000000 0503010001 070a01066d656d6f72790200')
        (wd/'Bots').mkdir(exist_ok=True)
        (wd/'Bots/LocalCommander.wasm').write_bytes(bot)
        ini+=f"\n[HouseBots]\nMulti2=LocalCommander.wasm\n[HouseBotDigests]\nMulti2={hashlib.sha256(bot).hexdigest()}\n"
        brief['bot_slot']=2
    if case in ('team','battle'):
        brief['skirmish']=True
    (wd/'spawn.ini').write_text(ini,encoding='utf-8')
    (wd/'mission.json').write_text(json.dumps(brief,ensure_ascii=False,indent=2),encoding='utf-8')


def engine_path(case, money_factor=1):
    name='vera20k-bot-layout.exe' if case in ('team','coop') else 'vera20k-bot-rules.exe'
    return ROOT/'bin'/name


def remember_money(path, factor):
    """Change just the chosen slider value, keeping comments and file encoding."""
    if type(factor) is not int or not 1 <= factor <= 10:
        raise ValueError('本地AI金钱倍率须为1到10的整数')
    original=path.read_bytes()
    lines=original.decode('utf-8').splitlines(keepends=True)
    section=False
    insert=None
    for i,line in enumerate(lines):
        text=line.lstrip('\ufeff').strip()
        if text.startswith('['):
            section=text.lower()=='[localai]'
            if section:
                insert=i+1
        elif section and re.match(r'(?i)^MoneyMultiplier\s*[=:]',text):
            lines[i]=re.sub(r'(?i)^(\s*MoneyMultiplier\s*[=:]\s*)\d+',lambda m:m[1]+str(factor),line)
            break
    else:
        if insert is None:
            raise ValueError('缺少 LocalAI 配置')
        newline='\r\n' if b'\r\n' in original else '\n'
        lines.insert(insert,'MoneyMultiplier='+str(factor)+newline)
    updated=''.join(lines).encode('utf-8')
    if updated!=original:
        import tempfile
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
            tmp=Path(temp.name)
            temp.write(updated)
        try:
            if path.read_bytes()!=original:
                raise OSError('Launcher.ini 已更改')
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)


def game_environment(args, wd):
    env=dict(os.environ,VERA20K_ISOLATED_SPAWN='1',VERA_MO_AI_DIR=str(wd),RUST_LOG='info')
    env.pop('OPENAI_API_KEY',None)
    env.pop('VERA_MO_ALLY', None)
    env.pop('VERA_MO_MONEY_FACTOR',None)
    env.pop('VERA_MO_SHARED_SIGHT',None)
    env.pop('VERA_MO_SURVEY_STEP',None)
    cfg=options()
    if cfg.get('vision') and cfg.get('dense_map'):
        env['VERA_MO_SURVEY_STEP']='4'
    if cfg['shared']:
        env['VERA_MO_SHARED_SIGHT']='1'
    # RenderGPU is read from the isolated VERA.INI. Honor only deliberate overrides.
    if args.case in ('coop','team'):
        env['VERA_MO_ALLY']='1'
        env['VERA_MO_MONEY_FACTOR']=str(getattr(args,'money_factor',None) or cfg.get('money_factor',1))
    # Normal GUI starts must never inherit hidden trial flags.
    for option in ('VERA20K_SPAWN_HIDDEN_WINDOW','VERA20K_SPAWN_LEAVE_AT_FRAME'):
        env.pop(option,None)
    env.pop('VERA20K_MO_VIDEO', None)
    if not args.hidden and options()['follow']:
        env['VERA20K_MO_VIDEO']=str(BRIDGE/'Client'/'RA2MO.ini')
    if args.hidden:
        env['VERA20K_SPAWN_HIDDEN_WINDOW']='1'
    if args.frames:
        env['VERA20K_SPAWN_LEAVE_AT_FRAME']=str(args.frames)
    return env


def show_teammate(args):
    return (args.case in ('team','coop') and not args.hidden and not args.probe_seat
            and not args.frames and options()['overlay'])


def start_teammate(wd,log):
    # No shell, no bridge to game input and no model credentials in the UI.
    try:
        return subprocess.Popen([sys.executable,'-B','-X','utf8','-u',ROOT/'teammate_window.py',wd],
            cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdout=log,stderr=subprocess.STDOUT,
            env={k:v for k,v in os.environ.items() if k.upper() not in ('OPENAI_API_KEY','STRATA_API_KEY')})
    except OSError:
        print('队友窗口启动失败，游戏继续。',flush=True)
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=['dawn','battle','coop','team'])
    parser.add_argument('--lobby',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--client',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--money-factor',type=int,choices=range(1,11),help=argparse.SUPPRESS)
    parser.add_argument('--hidden',action='store_true')
    parser.add_argument('--frames',type=int,default=0)
    parser.add_argument('--speed',type=int,choices=range(7),default=2)
    parser.add_argument('--probe-seat',action='store_true',help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.lobby is not None and args.case not in ('team','coop'):
        parser.error('--lobby requires team or coop')
    if args.client and not (args.case=='coop' or args.lobby is not None):
        parser.error('请选择本地AI房间或合作任务')
    if args.probe_seat and (not args.hidden or args.case not in ('team','coop')):
        parser.error('seat diagnostics require a bounded hidden bot match')
    if args.hidden and not args.frames:
        parser.error('hidden tests need --frames')
    if args.money_factor is not None:
        if not args.client or args.case not in ('team','coop'):
            parser.error('金钱倍率只用于本地AI')
        if not args.hidden:
            try:
                remember_money(BRIDGE/'Launcher.ini',args.money_factor)
            except OSError:
                print('未保存金钱倍率，本局仍使用所选倍率。',flush=True)
    if not args.probe_seat:
        from commander import config,key
        try:
            key(config())
        except (OSError,ValueError,KeyError):
            parser.error('请检查 Launcher.ini 中的 APIKeyFile 指向的密钥文件，未发送请求。')
    if args.client and not args.probe_seat:
        # Validate the local listener before starting a full-screen game. No key
        # or model prompt leaves the process during this check.
        try:
            addr=urlsplit(options()['base_url'])
            with socket.create_connection((addr.hostname,addr.port),timeout=2):
                pass
        except OSError:
            print('无法连接本地模型',addr.hostname,addr.port,file=sys.stderr)
            return 3
    wd=ROOT/'runs'/(args.case+'-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    wd.mkdir(parents=True)
    prepare(args.case, wd, args.speed, args.lobby)
    (wd/'.vera20k-isolated-spawn').touch()
    if args.hidden or args.frames or args.probe_seat:
        (wd/'trial').touch()
    from prepare import sync_profile
    sync_profile(wd,options())
    def linked_or_copy(src,dst):
        try:
            os.link(src,dst)
        except OSError:
            shutil.copyfile(src,dst)
    shutil.copytree(MOD,wd/'Mods/MO336',copy_function=linked_or_copy)
    env=game_environment(args, wd)
    exe=engine_path(args.case,int(env.get('VERA_MO_MONEY_FACTOR','1')))
    if args.case in ('team','coop'):
        print('本地AI Multi2 金钱倍率 ×'+env['VERA_MO_MONEY_FACTOR'],flush=True)
        (wd/'money-factor.txt').write_text(env['VERA_MO_MONEY_FACTOR'],encoding='ascii')
    print(wd,flush=True)
    with (wd/'console.log').open('wb') as log:
        game=subprocess.Popen([exe,'--settings-dir',wd,'--mod','MO336',*(['-NOAUDIO'] if args.hidden else []),'-SPAWN'],
                              cwd=wd,env=env,creationflags=getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0) if args.hidden else 0,stdout=log,stderr=subprocess.STDOUT)
        (wd/'pid').write_text(str(game.pid))
        driver_file='seat_probe.py' if args.probe_seat else ('bot_driver.py' if args.case in ('coop','team') else 'commander.py')
        driver=None
        window=None
        if show_teammate(args):
            (wd/'teammate.enabled').touch()
        try:
            driver=subprocess.Popen([sys.executable,'-B','-X','utf8','-u',ROOT/driver_file,wd],
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if args.client else 0,
                                    stdout=sys.stdout if args.client else None,
                                    stderr=subprocess.STDOUT if args.client else None,
                                    env={k:v for k,v in os.environ.items() if k!='OPENAI_API_KEY'})
        except OSError:
            game.terminate()
            game.wait(timeout=15)
            raise
        try:
            if show_teammate(args):
                window=start_teammate(wd,log)
            finished=None
            while game.poll() is None:
                if args.hidden and (wd/'spawn_result.json').exists():
                    finished=finished or time.monotonic()
                    if time.monotonic()-finished>12:
                        game.terminate()
                        game.wait(timeout=15)
                        break
                snapshot=wd/'state.json'
                if args.hidden and snapshot.exists() and time.time()-snapshot.stat().st_mtime>60:
                    game.terminate()
                    game.wait(timeout=12)
                    print('Stopped after 60s without a new simulation frame.')
                    break
                if args.hidden and not (wd/'state.json').exists() and time.time()-(wd/'pid').stat().st_mtime>120:
                    game.terminate()
                    raise RuntimeError('no snapshot in 120s')
                time.sleep(.25)
        finally:
            (wd/'closed').touch()
            if window:
                try:
                    window.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    window.terminate()
            if driver:
                try:
                    driver.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    driver.terminate()
    if options()['cross'] and args.case in ('team','coop') and not (wd/'trial').exists():
        # The client waits for this launcher, so run the optional local review
        # in its own hidden process, after the driver's final receipts.
        try:
            with (wd/'review.log').open('ab') as review:
                subprocess.Popen([sys.executable,'-B','-X','utf8',ROOT/'team_archive.py',wd],
                    cwd=ROOT,stdin=subprocess.DEVNULL,stdout=review,stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError:
            print('复盘进程未启动，下次开局自动补录统计。')
    report=wd/'spawn_result.json'
    if report.exists():
        result=json.loads(report.read_bytes())
        print({k:result.get(k) for k in ('result','frames','exit_code')})
    else:
        print((wd/'console.log').read_text(encoding='utf-8',errors='replace')[-650:])
    return game.returncode


if __name__ == '__main__':
    sys.exit(main())
