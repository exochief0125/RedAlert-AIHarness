# RedAlert-AIHarness

让本地大模型在《红色警戒 2》心灵终结 3.3.6 里担任你的电脑队友。你操作自己的部队，模型通过修改版 VERA20K 的离线接口指挥另一个席位。按 **Ctrl+F8** 可以直接给它下命令、询问战况或调整分工。

**[Windows 安装与构建](docs/SETUP.md) · [游戏内使用说明](使用说明.md) · [引擎补丁](engine/README.md) · [下载源码](https://github.com/exochief0125/RedAlert-AIHarness/releases/latest)**

Local LLM teammate for Mental Omega 3.3.6. This unofficial source release includes the Python controller, Windows launcher source and a patch for VERA20K. Bring your own game files and local inference server.

## 先玩一局

这是 Windows x64 源码版。按[安装说明](docs/SETUP.md)准备自有游戏文件、编译引擎并在新目录组装。组装脚本会生成独立游戏副本、启动程序和 Python 环境。请把模型服务运行在本机，使用支持流式输出的 OpenAI 兼容接口。

1. 编辑**输出目录**的 `Launcher.ini`，把 `BaseURL` 和 `Model` 换成本机服务实际参数。需要鉴权时，将 `APIKeyFile` 指向本地密钥文件。
2. 运行「检查配置.cmd」，通过后双击「启动心灵终结.exe」。
3. 进入 **Skirmish → Standard**，让第一名电脑和你同队，加入至少一个对手，勾选 **Local AI**。
4. 按 **Ctrl+F8** 打开队内对话。试着先说“暂停进攻”，准备好再说“解除停攻，全军进攻”。在行动记录里核对实际下单和引擎回执。

选装 LAN 组件后，可以单人在 LAN 大厅创建合作任务房间，和本地 AI 组队。对局由一个离线进程运行。真人联网房间请关闭 Local AI。

## 队友如何做决定

| 模块 | 行为 | 源码入口 |
| --- | --- | --- |
| 战场情报 | 读取己方和共享视野内的单位、地形、经济与任务事件。可给视觉模型附加战术图 | [战术上下文](AI/model_harness.py) · [地图](AI/vision_lane.py) |
| 战术执行 | 协调生产、放置、侦察、编队与进攻，等待引擎确认下单结果 | [调度](AI/bot_driver.py) · [部队控制](AI/field_command.py) |
| 配兵与出击 | 结合子阵营、解锁科技、敌情及过去出征的编成选择兵种，单独调度空中支援 | [配兵](AI/column_mix.py) · [空中支援](AI/wing_support.py) |
| 玩家命令 | 单独处理聊天，明确的停攻和恢复命令在本局持续生效。停攻时单位仍可原地自卫 | [对话](AI/dialog_lane.py) · [持续指令](AI/standing_orders.py) |
| 长期记忆 | 记录聊天、行动和复盘，在后续对局检索历史经验 | [对局存档](AI/team_archive.py) · [复盘](AI/war_lessons.py) |
| 后台战略 | 在支持 Strata 队列检测的服务上利用空闲时间生成建议 | [战略调度](AI/strategy_lane.py) |

[示例配置](Launcher.example.ini)默认使用文本情报、自动选择显卡、1 倍 AI 资金。默认关闭依赖 Strata 队列检测的后台战略请求。视觉模型可打开 `[Vision]` 下的 `ModelImages`。不同模型的响应速度、指令理解和战术表现会有差异。

## 验证与隐私

- [测试目录](Tests/)覆盖命令优先级、聊天解析、记忆、生产和编队等场景。部分用例读取游戏规则及任务文件，须在完成组装后运行。
- 在源码根目录打开 PowerShell，使用刚组装的副本执行下列命令。把第一行替换为自己的路径。

```powershell
$game = (Resolve-Path ..\MyLocalGame).Path
& "$game\Runtime\Python\python.exe" -B -X utf8 -m unittest discover -s .\Tests -p 'test*.py'
```

模型请求仅支持本机回环地址。把密钥文件放在源码目录之外。`Launcher.ini`、游戏副本、模型权重、个人聊天、对局日志和记忆数据库都不随源码发布。不要把组装目录直接提交到 Git。

## 项目来源

本项目基于 [YuriPlanet/vera20k](https://github.com/YuriPlanet/vera20k) 的指定提交，配合[心灵终结](https://www.mentalomega.com/)使用。引擎修改的来源、版本、GPL 许可和附加声明见[引擎目录](engine/README.md)。本项目由玩家独立维护，与 EA、心灵终结团队及 VERA20K 官方无隶属关系。
