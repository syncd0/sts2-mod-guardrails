# sts2-mod-guardrails

[中文](#中文) | [English](#english)

<a id="中文"></a>

## 中文

《杀戮尖塔 2》（Slay the Spire 2）模组的工程护栏：一个静态检查脚本、几个可复用的 C# 类、给 AI agent 的 skill 和本地工具，以及一套模板。
支持 [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib)，也支持 [BaseLib-StS2](https://github.com/Alchyr/BaseLib-StS2) 和直接用 Harmony 的模组。
目标是让模组在多轮迭代（尤其是 AI 辅助迭代）之后不变成「补丁修补丁、静默失效、bug 越修越多」的样子。

这些东西都是从一个真实模组的重写中整理出来的：57 件遗物、联机交易、旧存档兼容，经历了十几个版本。
在那个模组上，检查脚本识别出 141 个模型类、66 个补丁类，结果为 0 个错误、76 个警告（警告都是已知的待办）。

[接入 Codex 和 Claude Code](tools/mcp/README.md) · 本地 MCP 服务，默认只读。

[Agent 迭代指南](tools/agent.md) · 项目上下文、JSON 诊断、影响分析、隔离部署与回滚、运行时观测和日志诊断。

[Agent 查询游戏和框架 API](tools/api/README.md) · 写代码前用 Roslyn 查询本地 DLL 中的类型、重载、泛型约束和可重写钩子，结果为 JSON。

### 为什么需要

模组代码变成屎山，通常不是因为哪一处写得烂，而是几种模式反复出现：

| 模式 | 后果 | 这里怎么防 |
|---|---|---|
| 补丁装不上只记一行日志 | 遗物静默变空壳，或只生效一半（借出的遗物收不回来），破坏存档 | 按功能管理补丁：必需补丁缺失，整个功能停用 |
| 补丁修补丁 | 补丁越来越多，执行顺序靠 Harmony 优先级碰运气 | 补丁登记表 + 「原生钩子 → 框架（RitsuLib / BaseLib）→ 补丁」的判断顺序 |
| 静态状态没人清 | 上一局的状态带进下一局 | `RunScope` 统一在对局初始化前清理 |
| 裸 `bool` 防重入 | await 的任务没完成时永久卡住，遗物再也不触发 | `HookLatch`：战斗边界自愈、世代令牌、拦截日志 |
| 改类名或命名空间 | ModelId 变了，旧存档读不出、联机对不上 | ID 清单比对 |
| `System.Random` | 联机各端结果不同 | 静态检查 |
| 没有游戏就凭猜测改代码 | 每个 agent 猜一种行为，代码里叠满互相矛盾的修复 | 实机测试交接：写清步骤和预期，等回报再改 |

### 工作流

```mermaid
flowchart TD
    A["写代码（人或 AI）"] --> B["冷检查：guardrails.py check<br/>IDE 里由 Sts2Guardrails.targets 每次编译前自动跑"]
    B -->|有错误| A
    B -->|通过| C["编译：build.sh / build.ps1<br/>不装游戏也能编"]
    C -->|失败| A
    C -->|成功| D{"本机有游戏<br/>和 STS2MCP？"}
    D -->|有| E["sts2-verify：写测试计划、部署<br/>sts2_preflight.py 预检"]
    E -->|预检失败| F["修环境：重新复制 DLL、重启游戏"]
    F --> E
    E -->|预检通过| G["sts2-tester 子代理<br/>用 STS2MCP 操作游戏、读状态"]
    G -->|BLOCKED| H["你在游戏控制台输入命令"]
    H --> G
    D -->|没有| I["real-game-handoff<br/>写实机测试交接"]
    I --> J["有游戏的测试 agent<br/>按 sts2mcp-tester 执行"]
    G --> K["回报 + gamelog.py 截取的日志"]
    J --> K
    K --> L{"主会话逐条复核"}
    L -->|确认的问题| M["按证据修复"]
    L -->|存疑| N["补日志，下一轮再测"]
    L -->|环境问题| F
    L -->|全部通过| O["发布"]
    M --> A
    N --> A
```

两条规则贯穿整个流程：**冷检查不过不进实机**；**没有实机证据不改游戏行为相关的代码**。子代理只拿到 STS2MCP 和只读工具，改不了代码；修不修、怎么修由主会话依据回报里的证据决定。

### 内容

| 路径 | 是什么 |
|---|---|
| `tools/guardrails.py` | 静态检查。只需要 Python 3.10+，不需要游戏、不需要编译 |
| `tools/env.sh`、`tools/build.sh` | 在 macOS / Linux 上不装游戏编译模组（用 NuGet 上的引用程序集） |
| `tools/env.ps1`、`tools/build.ps1` | 同上，Windows（PowerShell 5.1 / 7）版；机器上有游戏时可改用游戏自带的程序集 |
| `src/Guardrails/Core/` | 可复用的 C# 源码，不依赖任何框架，必须复制：`Guardrails`、`HookLatch`、`RunScope`、`Features` / `HookSpec`（按功能管理补丁）、`PatchHost`、`RelicQueries` |
| `src/Guardrails/RitsuLib/` | RitsuLib 适配：`HookSpec.Of<T>()`、`HookSpec.Dynamic<T>(...)`、`GuardrailsRitsuLib.RunScopeFeature()`、`LegacyIdRegistration` |
| `src/Guardrails/Harmony/` | Harmony / BaseLib 适配：`HookSpec.Harmony(typeof(X))`、`GuardrailsHarmony.Category`、`GuardrailsHarmony.RunScopeFeature()` |
| `sample/` | RitsuLib 示例模组（Core + RitsuLib），演示上面每个类怎么用，同时用来确认这些源码能编译 |
| `sample-baselib/` | BaseLib 示例模组（Core + Harmony） |
| `tools/gamelog.py` | 给实机测试者：按用例截取游戏日志 `godot.log`（开始和结束各记一个标记），去掉 Steam ID 和系统用户名 |
| `tools/agent.py`、`tools/api/`、`tools/deploy.py`、`tools/mcp/` | 给 AI agent 的本地工具：项目上下文、API 查询、影响分析、隔离部署与回滚，可接成 MCP 服务 |
| `tools/sts2_preflight.py` | 实机测试开测前预检：部署的 DLL 是不是刚编译的那个、游戏里跑的是不是这一版、STS2MCP 是不是这个游戏的、模组有没有加载 |
| `skills/` | 给 Claude Code 等 agent 的 skill：`sts2-mod-guardrails`、`real-game-handoff`（写交接）、`sts2mcp-tester`（用 STS2MCP 执行交接）、`sts2-verify`（本机有游戏时：冷检查后派子代理实机检查） |
| `templates/` | `AGENTS.md`、补丁登记表、实机测试交接、检查配置（`guardrails.json` 对应 RitsuLib，`guardrails-baselib.json` 对应 BaseLib）、CI 工作流、`Sts2Guardrails.targets`（编译时自动检查）、`claude-agents/sts2-tester.md`（实机测试子代理）、`sts2mcp.mcp.json`（STS2MCP 的 MCP 配置示例） |

skill、模板和检查脚本的提示信息是中文写的；规则名和 C# API 用英文。

### 快速开始

#### 1. 静态检查

把 `templates/guardrails.json`（RitsuLib 模组）或 `templates/guardrails-baselib.json`（BaseLib / 纯 Harmony 模组）复制到模组仓库根目录，按你的目录结构改路径，然后：

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py check
```

有「错误」时退出码为 1，`--strict` 时「警告」也算失败，`--json` 输出机器可读结果。配置写错、源码目录不存在或没有任何 `.cs` 文件时退出码为 2，不会当成通过。

发布一个版本后，记录当前所有模型类和存档字段：

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py snapshot
```

把生成的 `guardrails-ids.json` 提交进仓库。之后谁改了已发布模型的类名、命名空间，或删了 `[SavedProperty]`，`check` 都会报错。

新清单会丢掉旧清单里的内容时，`snapshot` 拒绝写入并列出丢了什么；确认这些从未发布过，再加 `--allow-removals`。

如果需要兼容多个已发布版本，把各版的 ID 清单另存为只读副本。每个 `--against` 都会在当前清单之外再检查一个版本，适合发布前或在 CI 中使用。相对路径从运行命令的目录算起。

```bash
python3 -I tools/guardrails.py check --strict --against releases/v1.json --against releases/v2.json
```

检查只读源码和清单，不需要检出旧代码。结果会标明是哪一版缺了什么。Windows 用 `py -3` 替换 `python3`。显式指定的清单缺失、清单格式损坏、配置或清单包含重复键时返回 2。即使加 `--allow-removals`，也不能覆盖格式损坏的清单。

配置里的 `"framework"` 取 `"ritsulib"`（默认）、`"baselib"` 或 `"harmony"`，决定补丁类、登记写法和 ID 清单的识别方式。

单点放行：在代码行上（或上一行）写 `// guardrails:allow <规则名> <理由>`。全局缓存之类确实要跨局保留的静态字段，写 `// guardrails:global <理由>`。

#### 2. 不装游戏编译

```bash
tools/build.sh path/to/YourMod            # 或直接给 .csproj
```

第一次运行会把 .NET 9 SDK、`lamali.StS2.RefLib`（游戏引用程序集）、`STS2.RitsuLib` 和 `Alchyr.Sts2.BaseLib` 下载到 `~/.cache/sts2-mod-tools`。
工程里游戏程序集的 HintPath 要写成 `$(Sts2DataDir)/sts2.dll` 这种形式，RitsuLib 写成 `$(RitsuLibDir)/STS2-RitsuLib.dll`，BaseLib 用 `$(BaseLibDir)`，参考 `sample/Sample.csproj` 和 `sample-baselib/SampleBaseLib.csproj`。

可用环境变量：`STS2_TOOLS_ROOT`（工具放在哪）、`STS2_REFLIB_VERSION`、`RITSULIB_VERSION`、`BASELIB_VERSION`（默认 3.4.10，设为空则不下载 BaseLib）、`BUILD_SLOT`（多个 agent 同时编译时各用各的输出目录）、
`STS2_FETCH_SOURCES=1`（顺便下载 RitsuLib、BaseLib 源码和社区的 sts2-sim 模拟器源码作只读参考）。

注意：引用程序集只有签名、没有方法体。能编译不代表行为正确，游戏行为要实机验证。

#### 3. 复用 C# 类

把 `src/Guardrails/Core/` 复制进你的工程，再按框架加一个适配目录：RitsuLib 加 `src/Guardrails/RitsuLib/`，BaseLib 或纯 Harmony 加 `src/Guardrails/Harmony/`（两个都复制也能一起编译）。所有类型都是 `internal`。
模组入口第一行：

```csharp
// RitsuLib
Guardrails.Init("YourModId");
Features.InstallAll(FeatureTable.All());   // FeatureTable 里必须包含 GuardrailsRitsuLib.RunScopeFeature()

// BaseLib / Harmony：功能表里改成 GuardrailsHarmony.RunScopeFeature()
```

注意：`Features.InstallAll` 不再自动加入对局复位功能。功能表里必须自己放 `GuardrailsRitsuLib.RunScopeFeature()` 或 `GuardrailsHarmony.RunScopeFeature()`，否则 `InstallAll` 抛异常。
`Guardrails.Logger` 用游戏自带的 `Logger`（`new Logger(modId, LogType.Generic)`），所以 Core 不依赖 RitsuLib。

Harmony 补丁类用 `HookSpec.Harmony(typeof(X))` 登记，参数是 `Type` 而不是泛型：Harmony 补丁类通常是 static 类，static 类不能当泛型参数。

为什么是源码而不是 DLL：几个模组各带一份同名 DLL 时，游戏进程只会加载其中一个版本。复制源码后编译进你自己的程序集，互不影响。命名空间可以改成你自己的。

完整用法见 `sample/SampleMod.cs`（RitsuLib）和 `sample-baselib/SampleBaseLibMod.cs`（BaseLib）：功能表、遗物基类在 `IsAllowedInternal` 里排除停用功能、每实例的 `HookLatch`（克隆时重建）、`RunScope.Register`、`[SavedProperty]`。

##### BaseLib 模组

- **补丁迁移**：受功能表管理的补丁类是普通 Harmony 类，写 `[HarmonyPatch(...)]` 再加 `[HarmonyPatchCategory(GuardrailsHarmony.Category)]`（分类名是 `"guardrails"`），用 `HookSpec.Harmony(typeof(X))` 登记。每个类用独立的 Harmony 实例安装，任何目标失败就撤销这个类装上的全部目标。BaseLib 的 `TryPatchAll` 只记日志，多目标的类会留下装了一半的补丁。
  BaseLib 的 `TryPatchAll` 和 Harmony 的 `PatchAllUncategorized` 都跳过带分类的类，所以已有模组可以继续用 `TryPatchAll` 装旧补丁，再把补丁一个个挪进功能表，不会装两次。
- **不要调 `PatchAll`**：Harmony 的 `PatchAll` 不看分类（已对照 Harmony 源码核实），一用功能表就别再调它，否则补丁被装两次（检查规则 `patch-double-install`）。
- **非公开的游戏方法**用字符串目标，例如 `[HarmonyPatch(typeof(RunManager), "InitializeShared")]`。没有 publicizer 时 `nameof` 编译不过（BaseLib 自己用 Krafs.Publicizer）。
- **ModelId**：实现 `ICustomModel` 的类（继承任何 `Custom*Model`），ID 是「根命名空间第一段转大写 + `-` + 原版条目名」（条目名由类名推导，驼峰转大写下划线，例如 `HydrochloricAcid` → `HYDROCHLORIC_ACID`）。`[CustomID("X")]` 覆盖一切，且不被继承。所以改类名或根命名空间会破坏存档；在子命名空间之间移动是安全的；迁移旧模组时用 `[CustomID]` 钉住旧 ID。
- **`[Pool(typeof(...))]`**：`CustomCardModel`、`CustomRelicModel`、`CustomPotionModel` 必须有（可继承），没有的话 BaseLib 在注册时抛异常。例外：构造函数传 `autoAdd: false` 时 BaseLib 不注册它，也就不需要 Pool；检查规则不识别这种情况，需要时用 `guardrails:allow` 放行。
- **`SavedSpireField<TOwner, TVal>`**：必须是静态字段。存档键是「持有者类型短名_名字」，不含模组 Id，所以名字里自己带模组前缀避免和别的模组撞名；发布后不要改持有者类型和名字。
- BaseLib 没有对局生命周期事件，`RunScope` 的复位补丁仍然需要。BaseLib 自己的配置只在本地生效，联机时不会同步。

#### 4. 安装 skill

把 `skills/` 下的目录复制到 `~/.claude/skills/`（对所有项目生效），或模组仓库的 `.claude/skills/`（只对该仓库生效）。
`AGENTS.md` 模板复制到模组仓库根目录，按模组情况删改。

#### 5. CI

`templates/guardrails-ci.yml` 复制到模组仓库的 `.github/workflows/`，把 `<owner>` 换成本仓库所在的账号。它把本仓库检出到模组目录下的 `.guardrails`，检查时会自动跳过。

#### 6. Windows 开发者

- **检查脚本**：Windows 上一般没有 `python3` 命令，用 `py -3 -I tools\guardrails.py check`（Python 官方安装器自带 `py`）或 `python -I ...`。输出被重定向到文件时统一用 UTF-8，不会因为系统代码页乱码。
- **编译**　Windows PowerShell 5.1 和 PowerShell 7 均可运行。默认复用 PATH 中的 .NET 9 SDK，缺少时下载到 `%LOCALAPPDATA%\sts2-mod-tools`。工程目录包含多个项目时，请指定一个 `.csproj`。额外的 dotnet 参数请加引号，例如 `'-p:Foo=1'`。

```powershell
.\tools\build.ps1 .\sample -Framework RitsuLib
.\tools\build.ps1 .\sample-baselib -Framework BaseLib
.\tools\build.ps1 .\sample\Sample.csproj -Framework RitsuLib -Sts2Dir 'D:\SteamLibrary\steamapps\common\Slay the Spire 2'
```

- **只检查依赖**　运行 `.\tools\build.ps1 .\sample -Framework RitsuLib -CheckOnly`。可以同时传 `-Sts2Dir`。命令检查工程路径、.NET 9 SDK、游戏或 RefLib 的三个 DLL 及所选框架的配套 DLL，列出缺失或为空的文件。它不会下载、修复缓存或运行 MSBuild。返回 0 表示这些检查通过，2 表示路径或工程选择无效，3 表示缺少依赖。它不检查程序集版本兼容性或工程自身的 NuGet 依赖。
- **选择依赖**　不传 `-Framework` 时默认 `All`，沿用原有行为。单框架项目可以指定 `RitsuLib` 或 `BaseLib`，纯 Harmony 项目选 `Harmony`，跳过这两套框架包。直接运行 `. .\tools\env.ps1` 时可用 `-ModFramework` 做同样选择。
- **本机游戏**　依次采用显式 `-Sts2Dir`、`STS2_GAME_DIR`（游戏根目录）或 `STS2_GAME_DATA_DIR`（直接包含 `sts2.dll` 的目录）。支持相对路径、中文和空格。找到本地程序集时跳过 RefLib 下载。显式路径无效时返回 2，环境变量路径无效时警告并回退到引用包。依赖准备失败返回 3。工程自身的 NuGet 还原仍可能需要网络。
- **在 Visual Studio / Rider 里编译时自动检查**：在模组 `.csproj` 末尾加 `<Import Project="path\to\sts2-mod-guardrails\templates\Sts2Guardrails.targets" />`。每次编译前跑一遍检查，结果进错误列表，双击跳到对应行；有错误时编译停在复制进 mods 文件夹之前。用 `-p:RunGuardrails=false` 关掉，`-p:GuardrailsStrict=true` 让警告也算失败。命令行也可以直接用 `guardrails.py check --format msbuild` 得到同样的格式。
- **游戏路径**：这个 targets 文件也认常见模板的写法：Alchyr 的 BaseLib 模板用的 `Sts2Path`、社区教程用的 `Sts2Dir`、环境变量 `STS2_GAME_DATA_DIR`，都会换算成 `Sts2DataDir`（按系统选 `data_sts2_windows_x86_64` 等子目录）。已经设了 `Sts2DataDir` 的不会被改动。
- **换行符**：`.gitattributes` 把源码统一成 LF；检查脚本对 CRLF 文件给出的结果与 LF 完全相同（有测试覆盖）。

#### 7. 实机测试（STS2MCP）

写代码的 agent 往往没有游戏。这里的做法是：写代码的一方用 `real-game-handoff` skill 写交接文档，有游戏的测试 agent 用 `sts2mcp-tester` skill 照着执行，带着状态和日志回报，回报之前不凭猜测改游戏行为相关的代码。

- **分工**：[STS2MCP](https://github.com/Gennadiyev/STS2MCP) 负责读状态（遗物 id 和显示的计数、生命、金币、能力、战斗中的手牌和敌人）和操作（打牌、选路线、事件、商店、奖励，联机用 `mp_` 工具）；游戏自带控制台（`~`，需要 `full_console`）负责布置场景（`relic add`、`card`、`gold`、`fight`、`event`）；`tools/gamelog.py` 负责截日志。STS2MCP 读不到日志、存档字段和隐藏计数，这些靠模组自己打日志。
- **交接模板** `templates/real-game-handoff.md` 的每条用例分成「准备（控制台）」「操作（STS2MCP）」「正确结果（状态字段或日志原文）」三栏，回报模板要求写明 STS2MCP 版本。
- **版本**：STS2MCP 官方发布可能落后于游戏版本（写这段时官方发布针对 v0.107，较新版本的修复还在社区分支里）。测试者用哪个版本由测试者决定，回报里写明即可。
- **本机有游戏的开发者**：用 `sts2-verify` skill 一条龙完成：冷检查（静态检查、编译）→ 写测试计划 → 部署后用 `tools/sts2_preflight.py` 预检 → 逐条派 `sts2-tester` 子代理用 STS2MCP 实测 → 主会话截日志、写回报、逐条复核，整理成「确认的问题 / 存疑 / 环境问题」和下一步方向。准备：把 `templates/claude-agents/sts2-tester.md` 复制到模组仓库的 `.claude/agents/`，`skills/sts2mcp-tester` 装进 skills 目录，按 `templates/sts2mcp.mcp.json` 把 STS2MCP 接入 Claude Code。子代理只拿到 STS2MCP 和只读工具，改不了代码；需要人在游戏控制台输入命令时，它停下回报 `BLOCKED:`，主会话转给你，做完后让它接着测。
- **日志**：Windows 上一般在 `%APPDATA%\SlayTheSpire2\logs\godot.log`。每条用例开始和结束各跑一次 `gamelog.py mark`，再用 `since <开始标记> --until <结束标记>` 截取，`errors --since … --until …` 只看错误行。脱敏只覆盖 Steam ID 和用户目录名，分享前仍要看一眼。

### 检查规则

| 规则 | 默认 | 适用框架 | 说明 |
|---|---|---|---|
| `source-parse` | error | 全部 | `.cs` 文件的括号不配对，扫描结果不可信 |
| `loc-parse` | error | 全部 | 本地化 JSON 解析失败或某种语言缺表 |
| `loc-keys` | error | 全部 | 各语言同一张表的键不一致 |
| `loc-bbcode` | error | 全部 | BBCode 标签不配对 |
| `patch-unregistered` | error | 全部 | 补丁类没有登记，不会被安装。BaseLib / Harmony 下指带 guardrails 分类但没登记的类 |
| `patch-dangling` | error | 全部 | 登记了补丁，但找不到这个类 |
| `patch-undocumented` | warn | 全部 | 补丁类没写进补丁登记表 |
| `legacy-harmony` | warn | RitsuLib | 旧式 `[HarmonyPatch]`：绕过了功能表，失败时不会停用功能 |
| `patch-ungated` | warn | BaseLib / Harmony | `[HarmonyPatch]` 类没有 guardrails 分类：不受功能表管理，失败只记日志 |
| `patch-double-install` | error | BaseLib / Harmony | 已登记的补丁类还会被批量安装调用再装一次（模组任何地方调了 `PatchAll`，或已登记的类缺分类而模组又调了 `TryPatchAll` / `PatchAllUncategorized`） |
| `baselib-pool-missing` | error | BaseLib | `CustomCardModel` / `CustomRelicModel` / `CustomPotionModel` 的非抽象子类，自身和工程内祖先都没有 `[Pool]` |
| `baselib-saved-field` | error | BaseLib | `SavedSpireField` 不是静态字段、存档键重复，或名字读不出来（要写成字符串字面量、`nameof` 或 `const string`） |
| `nondeterministic-random` | error | 全部 | `System.Random`：联机各端结果不同 |
| `melted-relic-lookup` | warn | 全部 | `GetRelic<T>()` 可能命中已融化的副本 |
| `async-void-hook` | error | 全部 | `async void` 补丁方法（按约定名称，或带 `[HarmonyPostfix]` 等特性）：Harmony 不会等待它 |
| `static-state` | warn | 全部 | 可变静态字段没有登记到 `RunScope` |
| `empty-catch` | warn | 全部 | 空 catch |
| `id-manifest` | error | 全部 | 已发布模型被改名或删除，`[SavedProperty]` 被删除，两个模型 ID 相同，或 `[CustomID]` 的值读不出来。BaseLib 模式下 `ICustomModel` 类按 BaseLib 的规则（`[CustomID]` 的值，否则「根命名空间-类名」；真实 ID 用的是由类名推导的条目名，改类名同样会被发现）记录，并记录 `SavedSpireField` 键；清单里记着用的是哪种方案，方案对不上时 `check` 会报错，重新 `snapshot` 即可 |

级别可以在 `guardrails.json` 的 `rules` 里改成 `error` / `warn` / `off`。

### 已知局限

- 检查脚本不是完整的 C# 解析器，只认规则需要的结构：注释、字符串和插值、命名空间、类声明（含 partial 和主构造函数）、特性。认不出来的写法会报错，不会当作没问题；`#if` / `#else` 两个分支合在一起括号不配对时，只看第一个分支。
- `static-state` 按文件判断：清理登记写在别的文件里时会误报。建议把 `RunScope.Register` 和字段放在同一个文件。
- `id-manifest` 在 RitsuLib 模式下记录「命名空间.类名」，只覆盖本工程内继承链能追到 `model_roots` 的非抽象类。用 RitsuLib 自定义了 ID 的模型，改名时请另行核对。
- BaseLib 对不实现 `ICustomModel` 的类（继承原版模型的类）会按原版条目名推导 ID，检查脚本无法还原，只能保守地按完整类名记录。
- C# 类针对游戏 v0.115.0 和 RitsuLib 0.6.18 编译通过；BaseLib 支持针对 BaseLib 3.4.10 和游戏引用程序集 0.115.0 编译，尚未在真实游戏里测试；游戏更新后补丁目标可能变化，这正是「按功能停用」要处理的情况。
- 框架支持：RitsuLib 和 BaseLib / 纯 Harmony 都有适配（见「快速开始」第 3 步），用配置里的 `"framework"` 选择。

### 开发

```bash
python3 -I -m unittest discover -s tests       # 检查脚本、gamelog、预检、下载脚本的自测
dotnet run -c Release --project tests/csharp   # C# 部分的行为自测：替身接口，不需要游戏
python3 -I tools/guardrails.py check --strict  # 用自己检查自己：Core + RitsuLib 适配 + sample/
python3 -I tools/guardrails.py check --strict --config sample-baselib/guardrails.json  # Core + Harmony 适配 + sample-baselib/
tools/build.sh sample                          # 编译 RitsuLib 示例模组
tools/build.sh sample-baselib                  # 编译 BaseLib 示例模组
```

Windows 上把 `python3` 换成 `py -3`，`tools/build.sh` 换成 `tools\build.ps1`。CI 在 Ubuntu 和 Windows 上都跑上面全部步骤。

### 致谢

- [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib)（MIT）：本仓库的 C# 类建立在它的补丁、内容注册和日志 API 上。
- [BaseLib-StS2](https://github.com/Alchyr/BaseLib-StS2)（MIT，作者 Alchyr）：BaseLib 模组的适配和检查规则对照它的源码编写。
- `lamali.StS2.RefLib`：让没有游戏的机器也能编译模组的引用程序集包。
- [sts2-sim](https://github.com/iRyougi/sts2-sim)：社区移植的单人模拟器，查原版逻辑时的旁证。
- 本仓库的代码、检查规则和文档是在 Claude（Anthropic 的 AI 助手）协助下编写的。
- Codex 中的 GPT-6.3 Astra（OpenAI）：审核了本仓库的代码，并协助编写了 Windows 构建改进和给 AI agent 的本地工具。

### 许可证

MIT，见 `LICENSE`。

---

<a id="english"></a>

## English

Engineering guardrails for Slay the Spire 2 mods: a static checker, reusable C# classes, skills and local tools for AI agents, and a set of templates.
It supports [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib), and also [BaseLib-StS2](https://github.com/Alchyr/BaseLib-StS2) and mods that use plain Harmony.
The goal is to keep a mod from turning into "patches fixing patches, silent failures, more bugs with every fix" after many rounds of iteration, especially AI-assisted iteration.

Everything here was extracted from the rewrite of a real mod: 57 relics, multiplayer trading, backward-compatible saves, more than a dozen releases.
On that mod the checker found 141 model classes and 66 patch classes, with 0 errors and 76 warnings (all of them known to-do items).

[Connect Codex and Claude Code](tools/mcp/README.md) through the optional local stdio server.

[Agent iteration guide](tools/agent.md) covers project context, diagnostics, symbol impact, isolated deployment, rollback and runtime observations.

[Agent API queries](tools/api/README.md) use Roslyn to inspect local game and framework assemblies and return JSON signatures and override candidates.

### Why

Mod code rarely rots because of one bad piece of code. It rots because a few patterns keep coming back:

| Pattern | Consequence | Countermeasure here |
|---|---|---|
| A patch that fails to install only logs one line | The relic silently becomes an empty shell, or half works (a lent relic never comes back), corrupting saves | Patches are grouped into features: if a required patch is missing, the whole feature is disabled |
| Patches fixing patches | Patch count keeps growing; execution order depends on Harmony priorities | Patch register + the order "native hook → framework (RitsuLib / BaseLib) → patch" |
| Nobody clears static state | State from the previous run leaks into the next | `RunScope` clears it in one place, before the run initializes |
| A bare `bool` as a reentrancy guard | Stuck forever when an awaited task never completes; the relic never triggers again | `HookLatch`: self-heals at combat boundaries, generation tokens, logs every block |
| Renaming a class or namespace | The ModelId changes; old saves fail to load, multiplayer peers disagree | ID manifest comparison |
| `System.Random` | Peers compute different results | Static check |
| Changing code by guessing game behavior without the game | Each agent guesses differently; contradictory fixes pile up | Real-game handoff: write exact steps and expected results, wait for the report before changing code |

### Workflow

```mermaid
flowchart TD
    A["Write code (human or AI)"] --> B["Cold check: guardrails.py check<br/>runs before every build in the IDE via Sts2Guardrails.targets"]
    B -->|errors| A
    B -->|pass| C["Build: build.sh / build.ps1<br/>no game needed"]
    C -->|fails| A
    C -->|ok| D{"Game and STS2MCP<br/>on this machine?"}
    D -->|yes| E["sts2-verify: test plan, deploy<br/>sts2_preflight.py"]
    E -->|preflight fails| F["Fix the environment: copy the DLL again, restart the game"]
    F --> E
    E -->|preflight passes| G["sts2-tester subagent<br/>plays and reads state through STS2MCP"]
    G -->|BLOCKED| H["You type the game console command"]
    H --> G
    D -->|no| I["real-game-handoff<br/>write a real-game test handoff"]
    I --> J["A testing agent with the game<br/>follows sts2mcp-tester"]
    G --> K["Report + logs cut with gamelog.py"]
    J --> K
    K --> L{"Main session reviews each result"}
    L -->|confirmed issue| M["Fix, citing the evidence"]
    L -->|unclear| N["Add logging, retest next round"]
    L -->|environment problem| F
    L -->|all pass| O["Release"]
    M --> A
    N --> A
```

Two rules run through the whole loop: **nothing goes to the real game until the cold checks pass**, and **no code that depends on game behaviour changes without real-game evidence**. The subagent only gets STS2MCP and read-only tools, so it cannot change code; whether and how to fix is decided by the main session from the evidence in the report.

### Contents

| Path | What it is |
|---|---|
| `tools/guardrails.py` | Static checker. Needs only Python 3.10+; no game, no build |
| `tools/env.sh`, `tools/build.sh` | Build mods on macOS / Linux without the game (using the reference assemblies on NuGet) |
| `tools/env.ps1`, `tools/build.ps1` | The same for Windows (PowerShell 5.1 / 7); can use the installed game's assemblies instead |
| `src/Guardrails/Core/` | Reusable C# source with no framework dependency; always copy it: `Guardrails`, `HookLatch`, `RunScope`, `Features` / `HookSpec` (feature-gated patches), `PatchHost`, `RelicQueries` |
| `src/Guardrails/RitsuLib/` | RitsuLib adapter: `HookSpec.Of<T>()`, `HookSpec.Dynamic<T>(...)`, `GuardrailsRitsuLib.RunScopeFeature()`, `LegacyIdRegistration` |
| `src/Guardrails/Harmony/` | Harmony / BaseLib adapter: `HookSpec.Harmony(typeof(X))`, `GuardrailsHarmony.Category`, `GuardrailsHarmony.RunScopeFeature()` |
| `sample/` | RitsuLib sample mod (Core + RitsuLib) showing how to use each class; also proves the source compiles |
| `sample-baselib/` | BaseLib sample mod (Core + Harmony) |
| `tools/gamelog.py` | For real-game testers: cut the game's `godot.log` per test case (one mark before, one after), with Steam IDs and OS user names removed |
| `tools/agent.py`, `tools/api/`, `tools/deploy.py`, `tools/mcp/` | Local tools for AI agents: project context, API queries, impact analysis, isolated deployment and rollback; can run as an MCP server |
| `tools/sts2_preflight.py` | Pre-test check: is the deployed DLL the one just built, is that build the one running, does STS2MCP belong to this game, did the mod load |
| `skills/` | Skills for Claude Code and other agents: `sts2-mod-guardrails`, `real-game-handoff` (write a handoff), `sts2mcp-tester` (run a handoff with STS2MCP), `sts2-verify` (game on this machine: cold checks, then a subagent tests in the real game) |
| `templates/` | `AGENTS.md`, patch register, real-game handoff, checker config (`guardrails.json` for RitsuLib, `guardrails-baselib.json` for BaseLib), CI workflow, `Sts2Guardrails.targets` (check on every build), `claude-agents/sts2-tester.md` (real-game test subagent), `sts2mcp.mcp.json` (example MCP config for STS2MCP) |

The skills, templates and checker messages are written in Chinese; rule names and the C# API are in English.

### Quick start

#### 1. Static checks

Copy `templates/guardrails.json` (RitsuLib mods) or `templates/guardrails-baselib.json` (BaseLib / plain Harmony mods) to the root of your mod repository, adjust the paths, then run:

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py check
```

The exit code is 1 when there are errors. `--strict` also fails on warnings; `--json` prints machine-readable output. A broken config, a missing source folder or one without any `.cs` file gives exit code 2, never a pass.

After each release, record all model classes and saved fields:

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py snapshot
```

Commit the generated `guardrails-ids.json`. From then on, `check` reports an error whenever someone renames or moves a released model, or deletes a `[SavedProperty]`.

If the new manifest would lose anything the old one has, `snapshot` refuses to write and lists what is missing. Add `--allow-removals` only when those were never released.

To support several releases, keep a copy of each published ID manifest. Each `--against` adds one file to the normal checks without replacing the current manifest. Paths are relative to the working directory.

```bash
python3 -I tools/guardrails.py check --strict --against releases/v1.json --against releases/v2.json
```

This reads the current source and the manifests without checking out old code or writing files. Each loss identifies the affected release. On Windows use `py -3` in place of `python3`. A missing explicit manifest, malformed manifest or duplicate config or manifest key returns 2. Even `snapshot --allow-removals` refuses to overwrite a malformed manifest.

The config key `"framework"` is `"ritsulib"` (default), `"baselib"` or `"harmony"`; it decides how patch classes, registrations and the ID manifest are recognized.

To allow a single occurrence, put `// guardrails:allow <rule> <reason>` on the line (or the line above). For static fields that really must survive across runs, such as global caches, write `// guardrails:global <reason>`.

#### 2. Build without the game

```bash
tools/build.sh path/to/YourMod            # or pass the .csproj directly
```

The first run downloads the .NET 9 SDK, `lamali.StS2.RefLib` (game reference assemblies), `STS2.RitsuLib` and `Alchyr.Sts2.BaseLib` into `~/.cache/sts2-mod-tools`.
Your project should reference game assemblies as `$(Sts2DataDir)/sts2.dll`, RitsuLib as `$(RitsuLibDir)/STS2-RitsuLib.dll`, and BaseLib as `$(BaseLibDir)/BaseLib.dll`; see `sample/Sample.csproj` and `sample-baselib/SampleBaseLib.csproj`.

Environment variables: `STS2_TOOLS_ROOT` (where the tools go), `STS2_REFLIB_VERSION`, `RITSULIB_VERSION`, `BASELIB_VERSION` (default 3.4.10; set it empty to skip BaseLib), `BUILD_SLOT` (separate output folders when several agents build at once),
`STS2_FETCH_SOURCES=1` (also download the RitsuLib and BaseLib source and the community sts2-sim simulator source as read-only references).

Note: reference assemblies contain signatures only, no method bodies. A successful build does not mean correct behavior; verify game behavior in the real game.

#### 3. Reuse the C# classes

Copy `src/Guardrails/Core/` into your project, plus one adapter folder: `src/Guardrails/RitsuLib/` for RitsuLib, or `src/Guardrails/Harmony/` for BaseLib / plain Harmony (copying both also compiles together). Every type is `internal`.
At the top of your mod's entry point:

```csharp
// RitsuLib
Guardrails.Init("YourModId");
Features.InstallAll(FeatureTable.All());   // FeatureTable must include GuardrailsRitsuLib.RunScopeFeature()

// BaseLib / Harmony: use GuardrailsHarmony.RunScopeFeature() in the feature table instead
```

Note: `Features.InstallAll` no longer adds the run-scope feature automatically. Your feature table must include `GuardrailsRitsuLib.RunScopeFeature()` or `GuardrailsHarmony.RunScopeFeature()`, otherwise `InstallAll` throws.
`Guardrails.Logger` uses the vanilla game `Logger` (`new Logger(modId, LogType.Generic)`), so Core has no RitsuLib dependency.

Register Harmony patch classes with `HookSpec.Harmony(typeof(X))`. The parameter is a `Type`, not a generic argument, because Harmony patch classes are usually static and static types cannot be generic arguments.

Why source and not a DLL: when several mods each ship a DLL with the same name, the game process loads only one version of it. Copying the source compiles it into your own assembly, so mods never conflict. Feel free to rename the namespace.

See `sample/SampleMod.cs` (RitsuLib) and `sample-baselib/SampleBaseLibMod.cs` (BaseLib) for the full picture: the feature table, a relic base class that excludes disabled features in `IsAllowedInternal`, a per-instance `HookLatch` rebuilt on clone, `RunScope.Register`, and `[SavedProperty]`.

##### BaseLib mods

- **Migrating patches**: a feature-gated patch class is a normal Harmony class with `[HarmonyPatch(...)]` plus `[HarmonyPatchCategory(GuardrailsHarmony.Category)]` (the category is `"guardrails"`), registered with `HookSpec.Harmony(typeof(X))`. Each class is installed with its own Harmony instance; if any target fails, every target of that class is unpatched. BaseLib's `TryPatchAll` only logs, so a multi-target class can be left half-installed.
  BaseLib's `TryPatchAll` and Harmony's `PatchAllUncategorized` both skip categorized classes. An existing mod can keep calling `TryPatchAll` for its old patches and move patches into the feature table one by one without installing anything twice.
- **Do not call `PatchAll`**: Harmony's `PatchAll` ignores categories (verified in the Harmony source). Once you use the feature table, do not call it, or patches are installed twice (rule `patch-double-install`).
- **Non-public game methods** take a string target, e.g. `[HarmonyPatch(typeof(RunManager), "InitializeShared")]`. `nameof` does not compile without a publicizer (BaseLib itself uses Krafs.Publicizer).
- **ModelId**: for classes implementing `ICustomModel` (any `Custom*Model` subclass), the ID is the uppercase first segment of the root namespace + `-` + the vanilla entry name. `[CustomID("X")]` overrides everything and is not inherited. So renaming the class or the root namespace breaks saves; moving between sub-namespaces is safe; use `[CustomID]` to pin the old ID when migrating an existing mod.
- **`[Pool(typeof(...))]`** is mandatory for `CustomCardModel`, `CustomRelicModel` and `CustomPotionModel` (inherited). Without it BaseLib throws at registration. Exception: when the constructor is called with `autoAdd: false`, BaseLib does not register the model, so no Pool is needed; the checker does not recognize this case, so use `guardrails:allow` there.
- **`SavedSpireField<TOwner, TVal>`** must be a static field. Its save key is `{OwnerShortTypeName}_{name}` with no mod id, so put your mod prefix in the name to avoid collisions with other mods, and never rename the owner type or the name after release.
- BaseLib has no run lifecycle events, so the `RunScope` reset patch is still needed. BaseLib's own config is local-only and is not synced in multiplayer.

#### 4. Install the skills

Copy the folders under `skills/` into `~/.claude/skills/` (all projects) or your mod repository's `.claude/skills/` (that repository only).
Copy the `AGENTS.md` template to your mod repository root and adapt it.

#### 5. CI

Copy `templates/guardrails-ci.yml` into your mod repository's `.github/workflows/` and replace `<owner>` with the account hosting this repository. It checks this repository out to `.guardrails` inside your mod; the checker skips that folder automatically.

#### 6. Windows developers

- **Checker**: Windows usually has no `python3` command; use `py -3 -I tools\guardrails.py check` (the official Python installer ships `py`) or `python -I ...`. Output redirected to a file is always UTF-8, so it does not garble under the system code page.
- **Build** with Windows PowerShell 5.1 or PowerShell 7. The script reuses a .NET 9 SDK on PATH or installs one under `%LOCALAPPDATA%\sts2-mod-tools`. Pass a specific `.csproj` when a directory has multiple projects. Quote additional dotnet arguments such as `'-p:Foo=1'`.

```powershell
.\tools\build.ps1 .\sample -Framework RitsuLib
.\tools\build.ps1 .\sample-baselib -Framework BaseLib
.\tools\build.ps1 .\sample\Sample.csproj -Framework RitsuLib -Sts2Dir 'D:\SteamLibrary\steamapps\common\Slay the Spire 2'
```

- **Check dependencies** with `.\tools\build.ps1 .\sample -Framework RitsuLib -CheckOnly`, optionally adding `-Sts2Dir`. This checks the project path, .NET 9 SDK, the three game or RefLib DLLs and the selected framework's companion DLLs. It lists missing or empty files without downloading, repairing caches or running MSBuild. Exit codes are 0 for success, 2 for invalid paths or project selection and 3 for missing dependencies. This does not verify assembly compatibility or the project's own NuGet dependencies.
- **Dependencies** default to `-Framework All` for compatibility. Choose `RitsuLib` or `BaseLib` to fetch only one framework, or `Harmony` to skip both. When dot-sourcing `. .\tools\env.ps1`, use `-ModFramework` for the same selection.
- **Local game** paths are checked in priority order, starting with `-Sts2Dir`, then `STS2_GAME_DIR` (game root), then `STS2_GAME_DATA_DIR` (directory containing `sts2.dll`). Relative paths, spaces and Unicode are supported. Local assemblies skip the RefLib download. An invalid explicit path exits with code 2. Invalid environment paths warn and fall back to RefLib. Dependency setup failures exit with code 3. The project's own NuGet restore may still need network access.
- **Check on every build in Visual Studio / Rider**: add `<Import Project="path\to\sts2-mod-guardrails\templates\Sts2Guardrails.targets" />` at the end of your mod's `.csproj`. The checker runs before each compile, findings appear in the error list and double-clicking jumps to the line; on errors the build stops before the mod is copied into the mods folder. Turn it off with `-p:RunGuardrails=false`; make warnings fail with `-p:GuardrailsStrict=true`. On the command line, `guardrails.py check --format msbuild` produces the same format.
- **Game path**: the targets file also understands the common template conventions: `Sts2Path` (Alchyr's BaseLib template), `Sts2Dir` (community tutorial) and the `STS2_GAME_DATA_DIR` environment variable are all mapped to `Sts2DataDir` (picking `data_sts2_windows_x86_64` or the matching folder per OS). An existing `Sts2DataDir` is left alone.
- **Line endings**: `.gitattributes` normalizes sources to LF; the checker gives identical results for CRLF files (covered by a test).

#### 7. Real-game testing (STS2MCP)

The agent writing code often has no game. The workflow here: the coding side writes a handoff with the `real-game-handoff` skill; a testing agent that has the game runs it with the `sts2mcp-tester` skill and reports back with state and logs; until then, no code that depends on game behaviour is changed on a guess.

- **Who does what**: [STS2MCP](https://github.com/Gennadiyev/STS2MCP) reads state (relic ids and displayed counters, HP, gold, powers, hand and enemies in combat) and acts (play cards, map, events, shop, rewards; `mp_` tools in multiplayer). The game's own console (`~`, needs `full_console`) sets up scenarios (`relic add`, `card`, `gold`, `fight`, `event`). `tools/gamelog.py` cuts logs. STS2MCP cannot read logs, saved fields or hidden counters; the mod has to log those itself.
- **Handoff template**: in `templates/real-game-handoff.md` each case has "setup (console)", "steps (STS2MCP)" and "expected (state fields or log lines)" columns; the report template asks for the STS2MCP version.
- **Versions**: official STS2MCP releases can lag behind the game (at the time of writing the release targets v0.107 and fixes for newer builds live in community branches). The tester picks the build and states it in the report.
- **Developers with the game on their machine**: the `sts2-verify` skill runs the whole loop: cold checks (static checker, build) → test plan → deploy and run `tools/sts2_preflight.py` → a `sts2-tester` subagent tests case by case in the game through STS2MCP → the main session cuts logs, writes the report, reviews each result and sorts them into confirmed issues / unclear / environment problems with next steps. Setup: copy `templates/claude-agents/sts2-tester.md` into your mod repository's `.claude/agents/`, install `skills/sts2mcp-tester`, and connect STS2MCP to Claude Code following `templates/sts2mcp.mcp.json`. The subagent only gets STS2MCP and read-only tools, so it cannot change code; when a step needs a person to type a game console command, it stops with `BLOCKED:`, the main session asks you, and the same subagent resumes afterwards.
- **Logs**: on Windows usually `%APPDATA%\SlayTheSpire2\logs\godot.log`. run `gamelog.py mark` before and after each case, then cut with `since <start mark> --until <end mark>`; `errors --since … --until …` shows only errors. Redaction covers Steam IDs and user-folder names only; review before sharing.

### Rules

| Rule | Default | Framework | Meaning |
|---|---|---|---|
| `source-parse` | error | all | Unbalanced brackets in a `.cs` file, so the scan cannot be trusted |
| `loc-parse` | error | all | A localization JSON fails to parse, or a language is missing a table |
| `loc-keys` | error | all | Languages disagree on the keys of a table |
| `loc-bbcode` | error | all | Unpaired BBCode tags |
| `patch-unregistered` | error | all | A patch class is not registered, so it is never installed. In BaseLib / Harmony mode: a class with the guardrails category that is not registered |
| `patch-dangling` | error | all | A registered patch class does not exist |
| `patch-undocumented` | warn | all | A patch class is missing from the patch register |
| `legacy-harmony` | warn | RitsuLib | Old-style `[HarmonyPatch]`: bypasses the feature table, so failures do not disable anything |
| `patch-ungated` | warn | BaseLib / Harmony | A `[HarmonyPatch]` class without the guardrails category: not managed by the feature table, failure only logs |
| `patch-double-install` | error | BaseLib / Harmony | A registered patch class would also be installed by a bulk call (the mod calls `PatchAll` anywhere, or a registered class lacks the category while the mod calls `TryPatchAll` / `PatchAllUncategorized`) |
| `baselib-pool-missing` | error | BaseLib | A non-abstract subclass of `CustomCardModel` / `CustomRelicModel` / `CustomPotionModel` with no `[Pool]` on itself or an in-project ancestor |
| `baselib-saved-field` | error | BaseLib | A `SavedSpireField` that is not static, has a duplicate save key, or whose name cannot be read (use a string literal, `nameof` or a `const string`) |
| `nondeterministic-random` | error | all | `System.Random`: peers compute different results |
| `melted-relic-lookup` | warn | all | `GetRelic<T>()` may return a melted copy |
| `async-void-hook` | error | all | `async void` patch method (by conventional name or by `[HarmonyPostfix]` etc.): Harmony does not wait for it |
| `static-state` | warn | all | Mutable static field not registered with `RunScope` |
| `empty-catch` | warn | all | Empty catch block |
| `id-manifest` | error | all | A released model was renamed or removed, a `[SavedProperty]` was deleted, two models share an ID, or a `[CustomID]` value cannot be read. In BaseLib mode, `ICustomModel` classes are keyed by BaseLib's rule (the `[CustomID]` value, else `ROOTNS-ClassName`; the real ID uses the snake-case entry derived from the class name, so a class rename is still caught) and `SavedSpireField` keys are recorded too; the manifest stores which scheme it used, and `check` reports a mismatch (re-run `snapshot`) |

Change the level of any rule under `rules` in `guardrails.json`: `error`, `warn` or `off`.

### Known limitations

- The checker is not a full C# parser. It understands only what the rules need: comments, strings and interpolation, namespaces, class declarations (including partial classes and primary constructors) and attributes. Code it cannot read is reported as an error, not treated as fine. When the brackets do not match with both `#if` / `#else` branches present, only the first branch is read.
- `static-state` works per file: if the cleanup is registered in another file, you get a false positive. Keep `RunScope.Register` in the same file as the field.
- In RitsuLib mode `id-manifest` records `Namespace.Class` for non-abstract classes whose inheritance chain inside the project reaches one of `model_roots`. If you customized a model's ID through RitsuLib, double-check renames yourself.
- For classes that do not implement `ICustomModel` (subclasses of vanilla models), BaseLib derives the ID from the vanilla entry; the checker cannot reproduce that and treats them conservatively by full class name.
- The C# classes compile against game v0.115.0 and RitsuLib 0.6.18. The BaseLib support is compiled against BaseLib 3.4.10 and game reference assemblies 0.115.0, and has not been tested in the real game yet. Game updates may move patch targets; that is exactly the case feature gating handles.
- Framework support: both RitsuLib and BaseLib / plain Harmony have adapters (see Quick start step 3); choose with `"framework"` in the config.

### Development

```bash
python3 -I -m unittest discover -s tests       # checker, gamelog, preflight and download-script self-tests
dotnet run -c Release --project tests/csharp   # behaviour tests for the C# part: stub interfaces, no game needed
python3 -I tools/guardrails.py check --strict  # self-check: Core + RitsuLib adapter + sample/
python3 -I tools/guardrails.py check --strict --config sample-baselib/guardrails.json  # Core + Harmony adapter + sample-baselib/
tools/build.sh sample                          # build the RitsuLib sample mod
tools/build.sh sample-baselib                  # build the BaseLib sample mod
```

On Windows, use `py -3` instead of `python3` and `tools\build.ps1` instead of `tools/build.sh`. CI runs all of the above on both Ubuntu and Windows.

### Acknowledgements

- [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib) (MIT): the C# classes here build on its patching, content registration and logging APIs.
- [BaseLib-StS2](https://github.com/Alchyr/BaseLib-StS2) (MIT, by Alchyr): the BaseLib adapter and checker rules were written against its source.
- `lamali.StS2.RefLib`: the reference assembly package that lets machines without the game build mods.
- [sts2-sim](https://github.com/iRyougi/sts2-sim): a community single-player port, useful as secondary evidence of vanilla logic.
- The code, checker rules and docs in this repository were written with the help of Claude, an AI assistant by Anthropic.
- GPT-6.3 Astra in Codex (OpenAI): audited the code in this repository and helped write the Windows build improvements and the local tools for AI agents.

### License

MIT, see `LICENSE`.
