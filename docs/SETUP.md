# 在 Windows 上组装本地版

仓库提供 AI 代码、启动器源码和 VERA 补丁。游戏文件、模型和密钥由玩家在本机提供。组装脚本只读取来源，将启动器、引擎、游戏副本和 Python 环境写入一个**新目录**。首次组装需要磁盘空间保存三份主要模组资源，另需留出 Rust 编译缓存空间。

## 1. 准备本地文件

使用 Windows 10/11 x64、PowerShell 7、.NET Framework 4.8 和 Windows 完整版 CPython 3.12 x64。Python 安装时保留 Tcl/Tk 组件。下列命令在仓库根目录执行。

| 输入 | 内容 |
| --- | --- |
| `-MentalOmega` | 自备的完整心灵终结 3.3.6 英文客户端目录，包含 3.3.0 基础包、3.3.6 更新、简中游戏资源 `expandmo98.mix` 以及自己的尤里的复仇基础文件 |
| `-Vera` | 本机 VERA20K 0.5.2 官方安装目录，包含 `vera20k.exe`、`dxcompiler.dll`、`languages` 和 `Terrain` |
| `-Engine` | 在第 2 步编译出的定制 `vera20k.exe`，提供 AI 席位接口 |
| `-Destination` | 尚不存在的输出目录，须在游戏、源码和 Python 目录之外 |
| `-Cecil` | 可选。要在单人 LAN 房间玩合作任务，传入本机 `Mono.Cecil.dll` 的路径。验证用版本为 0.11.3 |

请从[心灵终结官网](https://www.mentalomega.com/)获取模组说明与资源，官方 VERA 可从 [v0.5.2 发行页](https://github.com/YuriPlanet/vera20k/releases/tag/v0.5.2) 获取。使用干净的英文客户端，保留其目录结构。检查根目录中有 `MentalOmegaClient.exe`、`version`、`RA2MO.ini`、`expandmo95.mix` 到 `expandmo99.mix`，以及 `gamemd.exe`、`BINKW32.dll`、`Blowfish.dll`、`ra2.mix`、`ra2md.mix`、`language.mix` 和 `langmd.mix`。请先确认来源可信，脚本生成的本地清单只用于校验复制期间的文件一致性。

## 2. 编译 VERA

按[引擎构建说明](../engine/README.md)安装 Git、Rust 和 Visual Studio C++ 生成工具，并确认 `python` 命令可用。准备新的引擎克隆。

```powershell
git clone --no-checkout https://github.com/YuriPlanet/vera20k.git ..\vera20k-local
git -C ..\vera20k-local checkout --detach ecf6c1dad2b9a7dd8435761939ca5fca2ba80e7d
$engine = .\engine\Build-Engine.ps1 -Source ..\vera20k-local
$engine
```

成功后在同一个 PowerShell 窗口继续。若已另行编译，可直接将 `$engine` 设为定制引擎文件的绝对路径。

## 3. 组装

先创建独立构建环境。下方示例从当前仓库的上一级目录读取游戏和 VERA，请替换成你的安装目录。

```powershell
py -3.12 -m venv ..\harness-build
$py = (Resolve-Path ..\harness-build\Scripts\python.exe).Path
& $py -m pip install "httpx==0.27.2" "requests>=2.32,<3" Pillow sniffio typing_extensions

$build = @{
    MentalOmega = '..\MO336'
    Vera = '..\VERA-0.5.2'
    Engine = $engine
    Python = $py
    Destination = '..\MentalOmega-LocalAI'
}

# 如需单人 LAN 合作，请在运行前取消下一行的注释并填写本机的 DLL 路径。
# $build.Cecil = '..\Mono.Cecil\lib\netstandard2.0\Mono.Cecil.dll'
.\scripts\build-local.ps1 @build
```

默认启用遭遇战。指定 `-Cecil` 后，还会在新副本中为三个受支持的英文客户端加入单人 LAN 房间的本地 AI 选项，并将该大厅使用的 1232、1233 端口分别调整为 31232、31233。未识别的客户端版本会中止这一步。原安装不受影响。普通真人局请使用原装客户端。

脚本编译两个 C# 启动器，复制 Python 与依赖，将同一个定制引擎放到 `AI\bin` 下的 `vera20k-bot-layout.exe` 和 `vera20k-bot-rules.exe`。随后自动执行离线自检。若中途失败，确认错误原因并改用另一个空闲目录名重试。脚本不覆盖旧目录。

## 4. 设置本地模型并开局

在输出目录打开 `Launcher.ini`，用实际参数替换示例中的地址和模型标识。后台服务需在本机支持流式 `POST /v1/chat/completions`。地址只接受回环主机，需包含端口。若服务无需鉴权，留空 `APIKeyFile`。需要时填本地文本文件路径，文件中只放密钥，勿把密钥写在配置项里。

```ini
[LocalAI]
BaseURL=http://127.0.0.1:8000/v1
Model=your-local-model
APIKeyFile=
CheckServerQueue=False
```

保留该节的其他设置。普通兼容服务使用 `CheckServerQueue=False`，此模式关闭依赖 Strata 队列信息的后台战略请求。初次建议保留 `ModelImages=False`，只发送文本战况。

1. 双击输出目录中的 **检查配置.cmd**。这一步不启动游戏、不调用模型，也不会验证密钥是否有效。
2. 启动本地模型服务，双击 **启动心灵终结.exe**。
3. 在 **Skirmish → Standard** 中选择至少三人的地图。让自己和第一名电脑同队，另外放置至少一个对手，勾选 **Local AI**。电脑席位由本地模型控制。
4. 若启用了 LAN 支持，进入 **LAN** 单人建房，选择合作任务，在第二个席位加入电脑盟友并勾选 **Local AI**。实际对局只启动一个离线 VERA 进程。
5. 对局中按 **Ctrl+F8** 与队友聊天，按 **Esc** 回到战场。其他操作见[使用说明](../使用说明.md)。

本地生成目录包含个人配置、游戏文件和之后产生的聊天与对局记录，请留在本机。源码仓库不提供开发内部固定地图实验用的 `Tools/Presets`，正常从客户端创建房间不需要这些文件。
