"""Create a separate, local Windows installation from the player's own files."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys


REPO = Path(__file__).resolve().parents[1]
PACKAGES = (
    "requests certifi charset_normalizer idna urllib3 httpx httpcore "
    "anyio h11 sniffio typing_extensions Pillow"
).split()


def plain(path):
    if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"不支持符号链接或目录联接。请使用本地文件 {path}")


def copy(src, dst, skip=()):
    plain(src)
    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        for child in src.iterdir():
            if child.name not in skip and child.name != "__pycache__" and child.suffix != ".pyc":
                copy(child, dst / child.name, skip)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as source, dst.open("xb") as output:
            shutil.copyfileobj(source, output, 1024 * 1024)


def python_runtime(dst):
    base = Path(sys.base_prefix)
    for name in ("python.exe", "pythonw.exe", "python312.dll", "python3.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt", "DLLs", "tcl"):
        copy(base / name, dst / name)
    copy(base / "Lib", dst / "Lib",
         ("site-packages", "test", "idlelib", "ensurepip", "venv", "turtledemo"))
    for name in PACKAGES:
        dist = metadata.distribution(name)
        for path in dist.files or ():
            if (path.is_absolute() or path.drive or ".." in path.parts or "__pycache__" in path.parts
                    or path.suffix == ".pyc" or path.name == "direct_url.json"):
                continue
            copy(Path(dist.locate_file(path)), dst / "Lib/site-packages" / path)
    (dst / "python312._pth").write_text(
        ".\nDLLs\nLib\nLib/site-packages\n../../AI\n../../Tools\n", encoding="ascii")


def manifest(mo):
    # Select a clean install only. Do not import saves, profiles, logs, or extra root files.
    names = ("Ares.dll Ares.dll.inj BINKW32.dll BLOWFISH.dll clientupdt.dat cncnet5.dll "
             "cncnet5mo.dll gamemd.exe langmd.mix language.mix mapsmo03.mix MentalOmegaClient.exe "
             "movmo03.mix multimo.mix qres.dat qres32.dll ra2.mix ra2md.mix RA2MO.ini Syringe.exe version").split()
    names.extend(f"expandmo{i}.mix" for i in range(95, 100))
    for folder in ("INI", "MapsMO", "Resources", "Maps", "Map Editor", "Map Renderer"):
        plain(mo / folder)
        for path in (mo / folder).rglob("*"):
            plain(path)
            if path.is_file():
                names.append(str(path.relative_to(mo)))
    result = {}
    for name in names:
        plain(mo / name)
        with (mo / name).open("rb") as data:
            result[name] = hashlib.file_digest(data, "sha256").hexdigest()
    return result


def edit_section(data, name, pattern, replacement):
    header = b"[" + name + b"]"
    pos = data.index(header)
    end = data.find(b"\n[", pos)
    end = len(data) if end < 0 else end
    updated, count = re.subn(pattern, replacement, data[pos:end], flags=re.M)
    if count != 1:
        raise ValueError(f"不支持此客户端的配置格式 {header!r}")
    return data[:pos] + updated + data[end:]


def template(mo, tools, cecil):
    target = tools / "Template"
    resources = target / "Resources"
    resources.mkdir(parents=True)
    defs = (mo / "Resources/ClientDefinitions.ini").read_bytes()
    for original, updated in [
        (b"GameLauncherExecutableName=Syringe.exe", b"GameLauncherExecutableName=MOEngine.exe"),
        (b"RegistryInstallPath=Westwood\\Mental Omega", b"RegistryInstallPath=Westwood\\Mental Omega VERA Portable"),
    ]:
        if defs.count(original) != 1:
            raise ValueError("请使用干净的英文客户端 3.3.6")
        defs = defs.replace(original, updated)
    (resources / "ClientDefinitions.ini").write_bytes(defs)
    data = (mo / "Resources/GameOptions.ini").read_bytes()
    pattern = rb"^CheckBoxes=([^\r\n]+)"
    data = edit_section(data, b"SkirmishLobby", pattern, rb"\g<0>,chkLocalAI")
    data = edit_section(data, b"MultiplayerGameLobby", pattern,
                        rb"\g<0>\r\nLANCheckBoxes=\g<1>,chkLanLocalAI")
    boxes = []
    for box, key, help_text in [
        ("chkLocalAI", "VeraLocalAI", "Team up with the first AI and add an opponent."),
        ("chkLanLocalAI", "VeraLanAI", "Host alone with the first AI as your ally."),
    ]:
        boxes.extend([f"[{box}]", "OptionName=Local AI", "Text=Local AI", f"SpawnIniOption={key}",
                      "Checked=False", "Location=806,225", f"ToolTip={help_text}", ""])
    (resources / "GameOptions.ini").write_bytes(data + b"\r\n" + "\r\n".join(boxes).encode("ascii"))
    if cecil:
        maps = (mo / "INI/MentalOmegaMaps.ini").read_bytes()
        for difficulty in (b"Easy", b"Medium", b"Hard"):
            maps = edit_section(maps, b"Co-Op " + difficulty, b"^HumanPlayersOnly=true", b"HumanPlayersOnly=false")
        (target / "INI").mkdir()
        (target / "INI/MentalOmegaMaps.ini").write_bytes(maps)
        for client in ("clientdx.exe", "clientogl.exe", "clientxna.exe"):
            copy(mo / "Resources" / client, resources / client)
        subprocess.run(["pwsh.exe", "-NoProfile", "-File", REPO / "scripts/lan-local.ps1",
                        "-Cecil", cecil, "-Install", tools.parent], check=True)


def assemble(mo, vera, engine, out, csc, cecil=None):
    if sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise ValueError("需要 Windows 64 位完整版 CPython 3.12")
    for path in (REPO, mo, vera, engine, Path(sys.base_prefix), Path(sys.prefix)):
        if path.is_relative_to(out) or out.is_relative_to(path):
            raise ValueError("输出目录须在源码、Python 和游戏安装目录之外")
    if b"Version=3.3.6" not in (mo / "version").read_bytes()[:80]:
        raise ValueError("需要心灵终结 3.3.6")
    if not all(p.is_file() for p in (engine, csc, vera / "vera20k.exe", REPO / "Launcher.example.ini")):
        raise FileNotFoundError("请检查引擎文件、.NET Framework 和 Launcher.example.ini")
    for name in PACKAGES:
        metadata.distribution(name)
    out.mkdir(parents=True, exist_ok=False)
    tools = out / "Tools"
    runtime = out / "Runtime/Python"
    for name in ("AI", "Tools"):
        for path in (REPO / name).glob("*.py"):
            copy(path, out / name / path.name)
    for name in ("使用说明.md", "检查配置.cmd"):
        if (REPO / name).is_file():
            copy(REPO / name, out / name)
    copy(REPO / "Launcher.example.ini", out / "Launcher.ini")
    for name in ("AI/lobby", "AI/memory", "AI/runs", "AI/Profile"):
        (out / name).mkdir()
    for name in ("dxcompiler.dll", "languages", "Terrain"):
        copy(vera / name, out / "Vera" / name)
        copy(vera / name, out / "AI/bin" / name)
    for name in ("vera20k.exe", "LICENSE-GPL", "THIRD_PARTY_LICENSES.html"):
        copy(vera / name, out / "Vera" / name)
    for name in ("vera20k-bot-layout.exe", "vera20k-bot-rules.exe"):
        copy(engine, out / "AI/bin" / name)
    print("正在生成独立 Python 环境及客户端启动配置", flush=True)
    python_runtime(runtime)
    copy(mo / "RA2MO.ini", tools / "Defaults/RA2MO.ini")
    template(mo, tools, cecil)
    src = REPO / "Tools/LauncherSource"
    compiler = [csc, "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", "/codepage:65001",
                "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll"]
    subprocess.run([*compiler, "/define:BOOT", "/out:" + str(out / "启动心灵终结.exe"),
                    src / "Portable.cs"], check=True)
    subprocess.run([*compiler, "/out:" + str(tools / "Template/MOEngine.exe"),
                    src / "Portable.cs", src / "MOEnginePortable.cs"], check=True)
    print("正在复制本机游戏资源并执行离线自检", flush=True)
    (tools / "source.json").write_text(json.dumps(manifest(mo)), encoding="utf8")
    env = dict(os.environ, TCL_LIBRARY=str(runtime / "tcl/tcl8.6"), TK_LIBRARY=str(runtime / "tcl/tk8.6"))
    init = ("import prepare, sys; from pathlib import Path; opt = prepare.read(); "
            "opt['source'] = Path(sys.argv[1]); prepare.init(opt); prepare.prepare('sync'); prepare.prepare('check')")
    subprocess.run([runtime / "python.exe", "-B", "-X", "utf8", "-c", init, mo], cwd=out, env=env, check=True)
    print("组装完成，支持遭遇战" + ("和单人 LAN 合作" if cecil else "。未启用 LAN 合作"))
    print(out)


if __name__ == "__main__":
    assemble(*(Path(arg).resolve() for arg in sys.argv[1:]))
