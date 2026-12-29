# RedAlert-AIHarness 的离线引擎补丁

这是基于 [YuriPlanet/vera20k](https://github.com/YuriPlanet/vera20k) 修改的非官方源码补丁，用于本地离线对局。它让指定电脑席位读取可见战场、接收指令和回报生产队列，并包含建造落点、驻军、散开、合作任务等兼容性修改。该补丁没有附带游戏资源、官方品牌图像或可执行程序。

## 在 Windows 上构建

准备 Git、Python 3.11 或更高版本、rustup 管理的 Rust stable（至少 1.97）及 Visual Studio C++ 生成工具。初次构建需下载 Rust 依赖。请使用独立的新克隆，在 RedAlert-AIHarness 仓库根目录打开 PowerShell。

```powershell
$base = 'ecf6c1dad2b9a7dd8435761939ca5fca2ba80e7d'
git clone --no-checkout https://github.com/YuriPlanet/vera20k.git ..\vera20k-local
git -C ..\vera20k-local checkout --detach $base
$engine = .\engine\Build-Engine.ps1 -Source ..\vera20k-local
$engine
```

脚本校验补丁、上游版本与修改后的完整源码树，将补丁暂存到指定克隆。它不会提交、推送或改写游戏安装目录。成功后 `$engine` 是编译出的 exe 路径，可传给[本地安装脚本](../scripts/build-local.ps1)的 `-Engine` 参数。

如要先审阅变更，使用 `.\engine\Build-Engine.ps1 -Source ..\vera20k-local -ApplyOnly`，再执行 `git -C ..\vera20k-local diff --cached`。移除 `-ApplyOnly` 重跑即可编译。若脚本报告文件变动，请保留原有工作，另建干净克隆。

<details>
<summary>手动应用与编译</summary>

在上面检出的干净克隆上，从 RedAlert-AIHarness 根目录依次运行。每一步都应成功，且 `git write-tree` 的结果应与下表匹配。

```powershell
$patch = (Resolve-Path .\engine\ai-harness.patch).Path
Push-Location ..\vera20k-local
git apply --check --index --whitespace=error-all $patch
git apply --index --whitespace=error-all $patch
git write-tree
python -m tools.cargo_run -- build --locked --profile fast --no-default-features --bin vera20k
python -m tools.cargo_run --resolve vera20k --profile fast
Pop-Location
```

</details>

## 版本核验

| 项目 | 标识 |
|---|---|
| 上游提交 | [ecf6c1dad2b9a7dd8435761939ca5fca2ba80e7d](https://github.com/YuriPlanet/vera20k/commit/ecf6c1dad2b9a7dd8435761939ca5fca2ba80e7d) |
| 修改版引擎本地提交 | `30798a3584ec3217b223097f9c284aa32c7819d2`，2026-12-29 |
| 补丁范围 | 25 个提交合并为 1 份差异，50 个 Rust、Cargo 和界面翻译文件 |
| [ai-harness.patch](ai-harness.patch) SHA-256 | `e38aecb1a48ba7542997a426e63a1f4fd0a8b55b30494c09305ef3a2b6f9e0fa` |
| 应用后 Git tree | `d97c25007644d6e666e1d61e3d29934f41b58aab` |

上游版本已固定。直接使用最新主分支或 v0.5.2 可能导致上下文不匹配。只需获取上游提交，修改版的本地提交号仅供追溯。源码树一致并不保证不同机器上的编译产物逐字节相同。

## 来源与许可

本目录中的引擎改动沿用上游 [GPL-3.0-only](LICENSE-GPL) 和 [上游声明](LEGAL.md)。上游作者为 Halvor Nikolai Rusten 及 VERA20K 贡献者。保留 [Ares Contributors](LICENSES/Ares.txt)、[Phobos Developers](https://github.com/Phobos-developers/Phobos)、[Kratos Authors](LICENSES/KratosPP.txt) 及 [OpenCC 贡献者](LICENSES/OpenCC.txt) 的署名和许可。

构建步骤用于本机运行。分发自行修改的构建前请阅读上游声明中的标识要求，移除或替换上游品牌图像并明确标识修改版。此项目与上游、EA 及心灵终结团队没有官方关联。
