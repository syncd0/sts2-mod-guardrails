# sts2-mod-guardrails

[中文](#中文) | [English](#english)

<a id="中文"></a>

## 中文

《杀戮尖塔 2》（Slay the Spire 2）模组的工程护栏：一个静态检查脚本、几个可复用的 C# 类、两个给 AI agent 的 skill，以及一套模板。
目标是让模组在多轮迭代（尤其是 AI 辅助迭代）之后不变成「补丁修补丁、静默失效、bug 越修越多」的样子。

这些东西都是从一个真实模组的重写中整理出来的：57 件遗物、联机交易、旧存档兼容，经历了十几个版本。
在那个模组上，检查脚本识别出 141 个模型类、66 个补丁类，结果为 0 个错误、76 个警告（警告都是已知的待办）。

### 为什么需要

模组代码变成屎山，通常不是因为哪一处写得烂，而是几种模式反复出现：

| 模式 | 后果 | 这里怎么防 |
|---|---|---|
| 补丁装不上只记一行日志 | 遗物静默变空壳，或只生效一半（借出的遗物收不回来），破坏存档 | 按功能管理补丁：必需补丁缺失，整个功能停用 |
| 补丁修补丁 | 补丁越来越多，执行顺序靠 Harmony 优先级碰运气 | 补丁登记表 + 「原生钩子 → RitsuLib → 补丁」的判断顺序 |
| 静态状态没人清 | 上一局的状态带进下一局 | `RunScope` 统一在对局初始化前清理 |
| 裸 `bool` 防重入 | await 的任务没完成时永久卡住，遗物再也不触发 | `HookLatch`：战斗边界自愈、世代令牌、拦截日志 |
| 改类名或命名空间 | ModelId 变了，旧存档读不出、联机对不上 | ID 清单比对 |
| `System.Random` | 联机各端结果不同 | 静态检查 |
| 没有游戏就凭猜测改代码 | 每个 agent 猜一种行为，代码里叠满互相矛盾的修复 | 实机测试交接：写清步骤和预期，等回报再改 |

### 内容

| 路径 | 是什么 |
|---|---|
| `tools/guardrails.py` | 静态检查。只需要 Python 3.10+，不需要游戏、不需要编译 |
| `tools/env.sh`、`tools/build.sh` | 在 macOS / Linux 上不装游戏编译模组（用 NuGet 上的引用程序集） |
| `src/Guardrails/` | 可复用的 C# 源码：`Features` / `HookSpec`（按功能管理补丁）、`RunScope`、`HookLatch`、`RelicQueries`、`LegacyIdRegistration` |
| `sample/` | 示例模组，演示上面每个类怎么用，同时用来确认这些源码能编译 |
| `skills/` | 给 Claude Code 等 agent 的 skill：`sts2-mod-guardrails`、`real-game-handoff` |
| `templates/` | `AGENTS.md`、补丁登记表、实机测试交接、检查配置、CI 工作流 |

### 快速开始

#### 1. 静态检查

把 `templates/guardrails.json` 复制到模组仓库根目录，按你的目录结构改路径，然后：

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py check
```

有「错误」时退出码为 1，`--strict` 时「警告」也算失败，`--json` 输出机器可读结果。

发布一个版本后，记录当前所有模型类和存档字段：

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py snapshot
```

把生成的 `guardrails-ids.json` 提交进仓库。之后谁改了已发布模型的类名、命名空间，或删了 `[SavedProperty]`，`check` 都会报错。

单点放行：在代码行上（或上一行）写 `// guardrails:allow <规则名> <理由>`。全局缓存之类确实要跨局保留的静态字段，写 `// guardrails:global <理由>`。

#### 2. 不装游戏编译

```bash
tools/build.sh path/to/YourMod            # 或直接给 .csproj
```

第一次运行会把 .NET 9 SDK、`lamali.StS2.RefLib`（游戏引用程序集）和 `STS2.RitsuLib` 下载到 `~/.cache/sts2-mod-tools`。
工程里游戏程序集的 HintPath 要写成 `$(Sts2DataDir)/sts2.dll` 这种形式，RitsuLib 写成 `$(RitsuLibDir)/STS2-RitsuLib.dll`，参考 `sample/Sample.csproj`。

可用环境变量：`STS2_TOOLS_ROOT`（工具放在哪）、`STS2_REFLIB_VERSION`、`RITSULIB_VERSION`、`BUILD_SLOT`（多个 agent 同时编译时各用各的输出目录）、
`STS2_FETCH_SOURCES=1`（顺便下载 RitsuLib 源码和社区的 sts2-sim 模拟器源码作只读参考）。

注意：引用程序集只有签名、没有方法体。能编译不代表行为正确，游戏行为要实机验证。

#### 3. 复用 C# 类

把 `src/Guardrails/` 整个复制进你的工程（所有类型都是 `internal`），在模组入口第一行：

```csharp
Guardrails.Init("YourModId");
Features.InstallAll(FeatureTable.All());   // 自动包含 RunScope 的复位补丁
```

为什么是源码而不是 DLL：几个模组各带一份同名 DLL 时，游戏进程只会加载其中一个版本。复制源码后编译进你自己的程序集，互不影响。命名空间可以改成你自己的。

完整用法见 `sample/SampleMod.cs`：功能表、遗物基类在 `IsAllowedInternal` 里排除停用功能、每实例的 `HookLatch`（克隆时重建）、`RunScope.Register`、`[SavedProperty]`。

#### 4. 安装 skill

把 `skills/` 下的目录复制到 `~/.claude/skills/`（对所有项目生效），或模组仓库的 `.claude/skills/`（只对该仓库生效）。
`AGENTS.md` 模板复制到模组仓库根目录，按模组情况删改。

#### 5. CI

`templates/guardrails-ci.yml` 复制到模组仓库的 `.github/workflows/`，把 `<owner>` 换成本仓库所在的账号。

### 检查规则

| 规则 | 默认 | 说明 |
|---|---|---|
| `loc-parse` | error | 本地化 JSON 解析失败或某种语言缺表 |
| `loc-keys` | error | 各语言同一张表的键不一致 |
| `loc-bbcode` | error | BBCode 标签不配对 |
| `patch-unregistered` | error | 补丁类没有登记，不会被安装 |
| `patch-dangling` | error | 登记了补丁，但找不到这个类 |
| `patch-undocumented` | warn | 补丁类没写进补丁登记表 |
| `legacy-harmony` | warn | 旧式 `[HarmonyPatch]`：绕过了功能表，失败时不会停用功能 |
| `nondeterministic-random` | error | `System.Random`：联机各端结果不同 |
| `melted-relic-lookup` | warn | `GetRelic<T>()` 可能命中已融化的副本 |
| `async-void-hook` | error | `async void` 补丁方法：Harmony 不会等待它 |
| `static-state` | warn | 可变静态字段没有登记到 `RunScope` |
| `empty-catch` | warn | 空 catch |
| `id-manifest` | error | 已发布模型被改名或删除，或 `[SavedProperty]` 被删除 |

级别可以在 `guardrails.json` 的 `rules` 里改成 `error` / `warn` / `off`。

### 已知局限

- 检查脚本用正则，不是真正的 C# 解析器。先去掉注释和字符串再匹配，误报不多，但不保证没有。
- `static-state` 按文件判断：清理登记写在别的文件里时会误报。建议把 `RunScope.Register` 和字段放在同一个文件。
- `id-manifest` 记录的是「命名空间.类名」，只覆盖本工程内继承链能追到 `model_roots` 的非抽象类。用 RitsuLib 自定义了 ID 的模型，改名时请另行核对。
- C# 类针对游戏 v0.115.0 和 RitsuLib 0.6.18 编译通过；游戏更新后补丁目标可能变化，这正是「按功能停用」要处理的情况。
- 框架支持：完整支持 [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib)。只用 BaseLib-StS2 的模组不能直接使用 C# 类（它们调用 RitsuLib 的补丁、日志和内容注册 API），但检查脚本里与框架无关的规则仍然可用（本地化、随机数、融化遗物、async void、空 catch、静态状态、ID 清单）。BaseLib 模组通常用 `[HarmonyPatch]` 写补丁，请在配置里把 `legacy-harmony` 设为 `off`；`patch-unregistered` 默认查找 `IPatchMethod` 和 `HookSpec`，对这类模组不起作用。以上对 BaseLib 的判断基于 Harmony 模组的常见写法，尚未对照 BaseLib 源码核实。

### 开发

```bash
python3 -I -m unittest discover -s tests       # 检查脚本的自测
python3 -I tools/guardrails.py check --strict  # 用自己检查自己（src/ 和 sample/）
tools/build.sh sample                          # 编译示例模组
```

### 致谢

- [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib)（MIT）：本仓库的 C# 类建立在它的补丁、内容注册和日志 API 上。
- `lamali.StS2.RefLib`：让没有游戏的机器也能编译模组的引用程序集包。
- [sts2-sim](https://github.com/iRyougi/sts2-sim)：社区移植的单人模拟器，查原版逻辑时的旁证。
- 本仓库的代码、检查规则和文档是在 Claude（Anthropic 的 AI 助手）协助下编写的。

### 许可证

MIT，见 `LICENSE`。

---

<a id="english"></a>

## English

Engineering guardrails for Slay the Spire 2 mods: a static checker, reusable C# classes, two skills for AI agents, and a set of templates.
The goal is to keep a mod from turning into "patches fixing patches, silent failures, more bugs with every fix" after many rounds of iteration, especially AI-assisted iteration.

Everything here was extracted from the rewrite of a real mod: 57 relics, multiplayer trading, backward-compatible saves, more than a dozen releases.
On that mod the checker found 141 model classes and 66 patch classes, with 0 errors and 76 warnings (all of them known to-do items).

### Why

Mod code rarely rots because of one bad piece of code. It rots because a few patterns keep coming back:

| Pattern | Consequence | Countermeasure here |
|---|---|---|
| A patch that fails to install only logs one line | The relic silently becomes an empty shell, or half works (a lent relic never comes back), corrupting saves | Patches are grouped into features: if a required patch is missing, the whole feature is disabled |
| Patches fixing patches | Patch count keeps growing; execution order depends on Harmony priorities | Patch register + the order "native hook → RitsuLib → patch" |
| Nobody clears static state | State from the previous run leaks into the next | `RunScope` clears it in one place, before the run initializes |
| A bare `bool` as a reentrancy guard | Stuck forever when an awaited task never completes; the relic never triggers again | `HookLatch`: self-heals at combat boundaries, generation tokens, logs every block |
| Renaming a class or namespace | The ModelId changes; old saves fail to load, multiplayer peers disagree | ID manifest comparison |
| `System.Random` | Peers compute different results | Static check |
| Changing code by guessing game behavior without the game | Each agent guesses differently; contradictory fixes pile up | Real-game handoff: write exact steps and expected results, wait for the report before changing code |

### Contents

| Path | What it is |
|---|---|
| `tools/guardrails.py` | Static checker. Needs only Python 3.10+; no game, no build |
| `tools/env.sh`, `tools/build.sh` | Build mods on macOS / Linux without the game (using the reference assemblies on NuGet) |
| `src/Guardrails/` | Reusable C# source: `Features` / `HookSpec` (feature-gated patches), `RunScope`, `HookLatch`, `RelicQueries`, `LegacyIdRegistration` |
| `sample/` | A sample mod showing how to use each class; also proves the source compiles |
| `skills/` | Skills for Claude Code and other agents: `sts2-mod-guardrails`, `real-game-handoff` |
| `templates/` | `AGENTS.md`, patch register, real-game handoff, checker config, CI workflow |

The skills, templates and checker messages are written in Chinese; rule names and the C# API are in English.

### Quick start

#### 1. Static checks

Copy `templates/guardrails.json` to the root of your mod repository, adjust the paths, then run:

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py check
```

The exit code is 1 when there are errors. `--strict` also fails on warnings; `--json` prints machine-readable output.

After each release, record all model classes and saved fields:

```bash
python3 -I path/to/sts2-mod-guardrails/tools/guardrails.py snapshot
```

Commit the generated `guardrails-ids.json`. From then on, `check` reports an error whenever someone renames or moves a released model, or deletes a `[SavedProperty]`.

To allow a single occurrence, put `// guardrails:allow <rule> <reason>` on the line (or the line above). For static fields that really must survive across runs, such as global caches, write `// guardrails:global <reason>`.

#### 2. Build without the game

```bash
tools/build.sh path/to/YourMod            # or pass the .csproj directly
```

The first run downloads the .NET 9 SDK, `lamali.StS2.RefLib` (game reference assemblies) and `STS2.RitsuLib` into `~/.cache/sts2-mod-tools`.
Your project should reference game assemblies as `$(Sts2DataDir)/sts2.dll` and RitsuLib as `$(RitsuLibDir)/STS2-RitsuLib.dll`; see `sample/Sample.csproj`.

Environment variables: `STS2_TOOLS_ROOT` (where the tools go), `STS2_REFLIB_VERSION`, `RITSULIB_VERSION`, `BUILD_SLOT` (separate output folders when several agents build at once),
`STS2_FETCH_SOURCES=1` (also download the RitsuLib source and the community sts2-sim simulator source as read-only references).

Note: reference assemblies contain signatures only, no method bodies. A successful build does not mean correct behavior; verify game behavior in the real game.

#### 3. Reuse the C# classes

Copy the whole `src/Guardrails/` folder into your project (every type is `internal`), then at the top of your mod's entry point:

```csharp
Guardrails.Init("YourModId");
Features.InstallAll(FeatureTable.All());   // includes the RunScope reset patch automatically
```

Why source and not a DLL: when several mods each ship a DLL with the same name, the game process loads only one version of it. Copying the source compiles it into your own assembly, so mods never conflict. Feel free to rename the namespace.

See `sample/SampleMod.cs` for the full picture: the feature table, a relic base class that excludes disabled features in `IsAllowedInternal`, a per-instance `HookLatch` rebuilt on clone, `RunScope.Register`, and `[SavedProperty]`.

#### 4. Install the skills

Copy the folders under `skills/` into `~/.claude/skills/` (all projects) or your mod repository's `.claude/skills/` (that repository only).
Copy the `AGENTS.md` template to your mod repository root and adapt it.

#### 5. CI

Copy `templates/guardrails-ci.yml` into your mod repository's `.github/workflows/` and replace `<owner>` with the account hosting this repository.

### Rules

| Rule | Default | Meaning |
|---|---|---|
| `loc-parse` | error | A localization JSON fails to parse, or a language is missing a table |
| `loc-keys` | error | Languages disagree on the keys of a table |
| `loc-bbcode` | error | Unpaired BBCode tags |
| `patch-unregistered` | error | A patch class is not registered, so it is never installed |
| `patch-dangling` | error | A registered patch class does not exist |
| `patch-undocumented` | warn | A patch class is missing from the patch register |
| `legacy-harmony` | warn | Old-style `[HarmonyPatch]`: bypasses the feature table, so failures do not disable anything |
| `nondeterministic-random` | error | `System.Random`: peers compute different results |
| `melted-relic-lookup` | warn | `GetRelic<T>()` may return a melted copy |
| `async-void-hook` | error | `async void` patch method: Harmony does not wait for it |
| `static-state` | warn | Mutable static field not registered with `RunScope` |
| `empty-catch` | warn | Empty catch block |
| `id-manifest` | error | A released model was renamed or removed, or a `[SavedProperty]` was deleted |

Change the level of any rule under `rules` in `guardrails.json`: `error`, `warn` or `off`.

### Known limitations

- The checker uses regular expressions, not a real C# parser. It strips comments and strings first, so false positives are rare but possible.
- `static-state` works per file: if the cleanup is registered in another file, you get a false positive. Keep `RunScope.Register` in the same file as the field.
- `id-manifest` records `Namespace.Class` for non-abstract classes whose inheritance chain inside the project reaches one of `model_roots`. If you customized a model's ID through RitsuLib, double-check renames yourself.
- The C# classes compile against game v0.115.0 and RitsuLib 0.6.18. Game updates may move patch targets; that is exactly the case feature gating handles.
- Framework support: [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib) is fully supported. Mods that use only BaseLib-StS2 cannot use the C# classes directly (they call RitsuLib's patching, logging and content registration APIs), but the framework-independent checker rules still apply (localization, randomness, melted relics, async void, empty catch, static state, ID manifest). BaseLib mods usually write patches with `[HarmonyPatch]`, so set `legacy-harmony` to `off` in the config; `patch-unregistered` looks for `IPatchMethod` and `HookSpec` by default and does nothing for such mods. These notes on BaseLib are based on common Harmony mod patterns and have not been verified against the BaseLib source.

### Development

```bash
python3 -I -m unittest discover -s tests       # checker self-tests
python3 -I tools/guardrails.py check --strict  # check this repository itself (src/ and sample/)
tools/build.sh sample                          # build the sample mod
```

### Acknowledgements

- [STS2-RitsuLib](https://github.com/BAKAOLC/STS2-RitsuLib) (MIT): the C# classes here build on its patching, content registration and logging APIs.
- `lamali.StS2.RefLib`: the reference assembly package that lets machines without the game build mods.
- [sts2-sim](https://github.com/iRyougi/sts2-sim): a community single-player port, useful as secondary evidence of vanilla logic.
- The code, checker rules and docs in this repository were written with the help of Claude, an AI assistant by Anthropic.

### License

MIT, see `LICENSE`.
