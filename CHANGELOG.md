# 更新日志 / Changelog

## v0.2.0 — 2026-12-21

这一版让「没查出问题」和「没能力查」分得清：检查、安装、预检遇到看不懂或没装上的情况时会报出来。另外加了本机实机检查流程，以及一套给 AI agent 用的本地工具。从 v0.1.0 升级前，先看「升级后可能要改的地方」。

This version separates "found nothing wrong" from "could not check": the checker, the patch installer and the preflight now report what they cannot read or what did not install. It also adds a local real-game testing workflow and a set of local tools for AI agents. Upgrading from v0.1.0? Read "May need changes on your side" first.

### 中文

**本机实机检查**
- 新增 `sts2-verify` skill：本机有游戏和 STS2MCP 的开发者，冷检查之后派 `sts2-tester` 子代理实机检查，主会话截日志、写回报、复核并整理下一步方向。
- 新增子代理定义模板 `templates/claude-agents/sts2-tester.md`（只给 STS2MCP 和只读工具）和 STS2MCP 的 MCP 配置示例 `templates/sts2mcp.mcp.json`。
- 新增 `tools/sts2_preflight.py`：开测前检查部署的 DLL 是否为刚编译的版本、游戏里跑的是不是这一版（比对 `Guardrails.Init` 写进日志的构建标识）、STS2MCP 是否可连且与日志一致、模组是否加载。没有证据的项目标「未验证」，不算通过。
- `sts2mcp-tester` skill 增加「作为子代理运行时」一节和固定的结果格式。

**给 AI agent 的本地工具**
- 新增 MCP 服务 `tools/mcp/server.py`，可接入 Codex 和 Claude Code。默认只读，构建、测试和部署要在启动参数里分别打开。
- 新增 API 查询 `tools/api`：用 SDK 自带的 Roslyn 查本地游戏和框架程序集里的类型、重载、可重写成员，以及某个符号在模组源码里的引用。
- 新增 `tools/agent.py`：用 JSON 输出项目上下文、检查结果、影响分析和运行时观测。
- 新增 `tools/deploy.py`：部署到专用的测试副本，带校验、回滚和中断恢复。macOS 用 `--mods-dir` 指定应用包里的 mods 目录。
- `gamelog.py diagnose` 把错误和堆栈归并成 JSON，并给出排查方向。
- 设环境变量 `STS2_GUARDRAILS_OBSERVE=1` 后，C# 源码会把补丁、功能和重置结果写成日志事件，供 `agent.py observe` 读取。默认关闭。

**升级后可能要改的地方**
- 配置里写错的规则级别、规则名和键名现在是错误（退出码 2）。以前 `"warning"` 这样的级别在 JSON 和 MSBuild 输出里会被当成通过。
- `snapshot` 会丢掉旧清单里的内容、源码目录不存在、或源码里有读不准的地方时，拒绝写入。确实要删时加 `--allow-removals`。
- `gamelog.py mark` 现在打印标记（`字节位置:行数:校验值`）而不是行号；`since` / `errors` 仍然接受行号，新增 `--until`。
- `Features.InstallAll` 抛异常之后，`IsRelicActive` 和 `IsEnabled` 一律返回 false（以前遗物照样进掉落池）；还没调用时 `IsRelicActive` 也返回 false。
- RitsuLib 补丁只要有目标没装上，就算失败并回滚，包括 `IsCritical` 为 false 的；标了 `IgnoreIfMissing` 的目标可以缺，但不能一个都没装上。
- 两个不同的动态补丁不能共用一个 `TOwner`，会直接抛异常。以前后一个会沿用前一个的安装结果。
- `LegacyIdRegistration.Verify()` 的返回值包含注册失败的模型。

**检查脚本**
- 能识别 partial 类、主构造函数、嵌套命名空间、using 别名；重复的模型 ID 会报错；注释掉的 `[CustomID]` 不再生效。
- `SavedSpireField` 的名字按构造函数参数读取，不会再被默认值或注释里的字符串干扰。
- 能查到插值字符串里的 `System.Random`、`Random r = new()`，以及带 `[HarmonyPostfix]` 等特性、名字任意的 `async void`。
- 新规则 `source-parse`（共 18 条）：文件括号不配对、扫描结果不可信时报错。
- 按文档接入的模组不再误报：识别功能表里的 `RunScopeFeature()` 调用，自动跳过模组目录里的护栏仓库本身。
- `check --against FILE` 可重复指定多个已发布版本的 ID 清单。配置和清单拒绝重复键，损坏的清单无法被快照覆盖。

**编译脚本**
- PowerShell 支持 `-CheckOnly`，不下载、不编译就能列出缺少的依赖。Bash 和 PowerShell 都会检查配套 DLL，正常构建时重新获取不完整的依赖包。
- Windows 构建支持用 `-Framework` 只下载需要的框架。使用本机游戏时跳过 RefLib，相对路径按调用位置解析。显式游戏路径错误、工程目录含多个项目时返回 2 并提示修正。

**其他**
- 两个示例：去掉加锁前的 `Reset`（那样重叠触发一个也拦不住），await 之后先确认对局没换再写状态。
- `HookLatch` 释放后不再在执行上下文里留下数据。
- 脱敏能识别紧挨着中文或下划线的 Steam ID，报错信息里的路径也会处理。
- `gamelog.py` 和预检逐行读取日志，内存占用不随日志变大。
- `env.sh` / `env.ps1`：同时运行或中途被杀时不会再用到半成品；下载失败时 `build.sh` / `build.ps1` 直接停下。
- `env.ps1` / `build.ps1` 加了 BOM。v0.1.0 的 `build.ps1` 在 Windows PowerShell 5.1 上解析不了中文，跑不起来。解压也不再依赖 `Expand-Archive`，在 5.1 上它可能不兼容。
- 新增 C# 行为自测（`tests/csharp`，替身接口）；CI 增加 Windows PowerShell 5.1 的步骤。

**已知局限**
- C# 部分只经过编译和替身接口的测试，**没有在真实游戏里运行过**；`sts2-verify` 流程也还没有在真实游戏上走过一遍。
- 预检判断「游戏里跑的是哪一版」依赖 `Guardrails.Init` 写的日志。没用这套源码的模组，这一项只会显示「未验证」。
- 给 agent 的工具同样没有在真实游戏里验证过，包括 macOS 应用包里的部署位置和运行时观测日志的实际格式。
- 静态检查仍不是完整的 C# 解析，见 README「已知局限」。

### English

**Testing in the real game locally**
- New `sts2-verify` skill: for developers with the game and STS2MCP locally, runs cold checks, then a `sts2-tester` subagent tests in the real game; the main session cuts logs, writes the report, reviews it and lists next steps.
- New subagent template `templates/claude-agents/sts2-tester.md` (STS2MCP and read-only tools only) and example MCP config `templates/sts2mcp.mcp.json`.
- New `tools/sts2_preflight.py`: checks that the deployed DLL is the one just built, that this build is the one running (by the build ID `Guardrails.Init` writes to the log), that STS2MCP is reachable and matches the log, and that the mod loaded. Anything without evidence is reported as unverified, not as a pass.
- `sts2mcp-tester` gains a "running as a subagent" section with a fixed result format.

**Local tools for AI agents**
- New MCP server `tools/mcp/server.py` for Codex and Claude Code. Read-only by default; building, testing and deploying each need a startup option.
- New API queries in `tools/api`: use the SDK's own Roslyn to look up types, overloads and overridable members in local game and framework assemblies, and references to a symbol in the mod's source.
- New `tools/agent.py`: project context, check results, impact analysis and runtime observations as JSON.
- New `tools/deploy.py`: deploys to a dedicated test copy with verification, rollback and recovery. On macOS `--mods-dir` points to the mods folder inside the app bundle.
- `gamelog.py diagnose` groups errors and stack traces into JSON with hints on where to look.
- With `STS2_GUARDRAILS_OBSERVE=1` the C# source logs patch, feature and reset results as events for `agent.py observe`. Off by default.

**May need changes on your side**
- Invalid rule levels, rule names and config keys are now errors (exit code 2). A level such as `"warning"` used to pass in JSON and MSBuild output.
- `snapshot` refuses to write when it would lose recorded entries, when the source folder is missing, or when some source cannot be read reliably. Use `--allow-removals` when you really mean to drop entries.
- `gamelog.py mark` prints a mark (`byte offset:lines:checksum`) instead of a line number; `since` / `errors` still accept line numbers and gain `--until`.
- After `Features.InstallAll` throws, `IsRelicActive` and `IsEnabled` always return false (relics used to stay in the pool). `IsRelicActive` is also false before `InstallAll` is called.
- A RitsuLib patch fails and rolls back if any target was not installed, including with `IsCritical` false. Targets marked `IgnoreIfMissing` may be absent, but not all of them.
- Two different dynamic patches may not share a `TOwner`; this now throws. The second one used to inherit the first one's result.
- `LegacyIdRegistration.Verify()` counts models that failed to register.

**Checker**
- Understands partial classes, primary constructors, nested namespaces and using aliases; reports duplicate model IDs; ignores commented-out `[CustomID]`.
- Reads `SavedSpireField` names from the constructor argument, no longer confused by strings in default values or comments.
- Finds `System.Random` inside interpolated strings, `Random r = new()`, and `async void` patch methods of any name marked with `[HarmonyPostfix]` and the like.
- New rule `source-parse` (18 in total): reports files with unbalanced brackets, whose scan cannot be trusted.
- No more false errors for mods set up as documented: it recognizes `RunScopeFeature()` calls and skips its own repository inside the mod folder.
- Repeat `check --against FILE` to verify multiple release manifests. Duplicate keys in configs and manifests are rejected, and snapshots cannot replace malformed manifests.

**Build scripts**
- PowerShell builds support `-CheckOnly` to list missing dependencies without downloading or compiling. Both shell scripts check companion DLLs and fetch incomplete packages again during normal builds.
- Windows builds can fetch only the selected framework with `-Framework` and skip RefLib when using a local game. Relative paths resolve from the caller's location. Invalid explicit game paths and ambiguous project directories exit with code 2.

**Other**
- Both samples: no `Reset` right before taking the latch (that let every overlapping trigger through), and the run is checked again after `await` before writing state.
- `HookLatch` leaves nothing in the execution context after release.
- Redaction handles Steam IDs next to CJK characters or underscores, and paths in error messages.
- `gamelog.py` and the preflight stream the log, so memory use does not grow with it.
- `env.sh` / `env.ps1`: parallel or killed runs no longer leave a partial package in use; `build.sh` / `build.ps1` stop when a download fails.
- `env.ps1` / `build.ps1` now have a BOM. v0.1.0's `build.ps1` could not be parsed by Windows PowerShell 5.1 at all. Unpacking no longer relies on `Expand-Archive`, which can be incompatible on 5.1.
- New C# behaviour tests (`tests/csharp`, stub interfaces); CI also runs Windows PowerShell 5.1.

**Known limitations**
- The C# code has only been compiled and tested against stub interfaces; it **has not run in the real game**. The `sts2-verify` workflow has not been exercised against the real game either.
- Knowing which build is running depends on the log line written by `Guardrails.Init`. Mods that do not use this source only get "unverified" for that item.
- The agent tools have not been verified in the real game either, including the deployment location inside the macOS app bundle and the actual format of the observation log lines.
- The checker is still not a full C# parser; see "Known limitations" in the README.

## v0.1.0 — 2026-12-19

第一个发布版本。从一个《杀戮尖塔 2》模组的长期迭代里提炼出来，目标是让用 AI 写模组的人少产出难以维护的代码。

First release, distilled from the long-running development of a Slay the Spire 2 mod. The aim is to keep AI-assisted ("vibe-coded") mods maintainable.

### 中文

**静态检查 `tools/guardrails.py`**（只需要 Python 3.10+，不需要游戏、不需要编译）

- 17 条规则：本地化（解析、各语言键一致、BBCode 配对）、补丁管理（未登记、悬空登记、未写登记表、旧式 Harmony、不受功能表管理、重复安装）、联机安全（非确定性随机、可能命中已融化遗物的查询、async void 补丁）、状态泄漏（可变静态字段未登记复位）、空 catch，以及 BaseLib 专用的 `[Pool]` 缺失和 `SavedSpireField` 检查。
- ID 清单：把模型 ID 和存档字段记成快照，之后改名、移动或删除会被拦下，避免旧存档和联机损坏。BaseLib 模式按 BaseLib 的 ID 规则计算，并记录 `SavedSpireField` 的存档键。
- `"framework"` 预设：`ritsulib`、`baselib`、`harmony`，各自启用适用的规则。
- `--format msbuild` 输出，可进 IDE 错误列表。

**可复用的 C# 源码 `src/Guardrails/`**（以源码形式复制进模组，避免多个模组之间同名 DLL 冲突）

- `Core/`（不依赖框架）：按功能管理补丁（某个补丁装不上时只停用对应功能）、局内状态统一复位 `RunScope`、防重入 `HookLatch`、只取未融化遗物的查询等。
- `RitsuLib/` 适配和 `Harmony/` 适配（BaseLib 模组用后者）。Harmony 适配逐个补丁类安装，任何一个目标失败就整类回滚，不会留下装了一半的补丁。
- 两个示例模组 `sample/`（RitsuLib）和 `sample-baselib/`（BaseLib），CI 里都会编译。

**不装游戏也能编译**

- `tools/build.sh`（macOS / Linux）和 `tools/build.ps1`（Windows PowerShell 5.1 / 7），用 NuGet 上的引用程序集；装了游戏时可以改用游戏自带的程序集。

**Windows 开发者**

- `templates/Sts2Guardrails.targets`：在 Visual Studio / Rider 里每次编译前自动检查，结果进错误列表，有错误时停在复制进 mods 文件夹之前；兼容 `Sts2Path`、`Sts2Dir`、`STS2_GAME_DATA_DIR` 等常见写法。
- 输出重定向时统一 UTF-8；CRLF 文件与 LF 结果一致；`.gitattributes` 统一换行符。

**给 AI agent 的 skill 和模板**

- `sts2-mod-guardrails`：写模组时的规则。
- `real-game-handoff`：本机没有游戏时，写实机测试交接文档，等回报再改代码。
- `sts2mcp-tester`：有游戏和 STS2MCP 的测试 agent 如何执行交接：用游戏控制台布置场景、用 STS2MCP 操作和读状态、按用例截取日志、写回报。
- `tools/gamelog.py`：按用例截取 `godot.log`，去掉 Steam ID 和系统用户名。
- 模板：`AGENTS.md`、补丁登记表、实机测试交接、检查配置、模组仓库用的 CI 工作流。

**CI**：Ubuntu 和 Windows 上跑单元测试、自检、两个示例的编译。

**已知局限**

- C# 部分针对游戏 v0.115.0、RitsuLib 0.6.18、BaseLib 3.4.10 编译通过，**没有在真实游戏里运行过**。
- Windows 端在 CI（PowerShell 7）上验证过；Windows PowerShell 5.1、Visual Studio / Rider 中的显示没有实测。
- STS2MCP 的官方发布落后于游戏版本，较新游戏版本需要社区修复版；游戏控制台命令来自社区资料，以游戏内 `help` 为准。
- 静态检查基于文本分析，不是完整的 C# 解析，见 README「已知局限」。

### English

**Static checker `tools/guardrails.py`** (Python 3.10+ only; no game, no build)

- 17 rules: localization (parse errors, keys consistent across languages, paired BBCode), patch management (unregistered, dangling, undocumented, legacy Harmony, ungated, double-installed), multiplayer safety (non-deterministic randomness, lookups that may hit a melted relic, async void patches), state leaks (mutable statics not reset per run), empty catch blocks, plus BaseLib-specific `[Pool]` and `SavedSpireField` checks.
- ID manifest: snapshots model IDs and saved fields so later renames, moves or deletions are caught before they break old saves and multiplayer. In BaseLib mode IDs follow BaseLib's scheme and `SavedSpireField` save keys are recorded.
- `"framework"` presets: `ritsulib`, `baselib`, `harmony`, each enabling the rules that apply.
- `--format msbuild` output for IDE error lists.

**Reusable C# source `src/Guardrails/`** (copied into the mod as source, avoiding same-name DLL conflicts between mods)

- `Core/` (no framework dependency): feature-gated patches (a patch that fails to install disables only its feature), per-run state reset via `RunScope`, re-entrancy guard `HookLatch`, unmelted-relic queries and more.
- `RitsuLib/` and `Harmony/` adapters (BaseLib mods use the latter). The Harmony adapter installs one patch class at a time and rolls the whole class back if any target fails, so no half-installed patches.
- Two sample mods, `sample/` (RitsuLib) and `sample-baselib/` (BaseLib), both built in CI.

**Build without the game**

- `tools/build.sh` (macOS / Linux) and `tools/build.ps1` (Windows PowerShell 5.1 / 7) using reference assemblies from NuGet; can use the installed game's assemblies instead.

**Windows developers**

- `templates/Sts2Guardrails.targets`: runs the checker before every build in Visual Studio / Rider, findings go to the error list, and errors stop the build before the mod is copied into the mods folder. Understands `Sts2Path`, `Sts2Dir` and `STS2_GAME_DATA_DIR`.
- UTF-8 output when redirected; identical results for CRLF files; `.gitattributes` normalizes line endings.

**Skills and templates for AI agents**

- `sts2-mod-guardrails`: rules for writing mods.
- `real-game-handoff`: when the game isn't available locally, write a real-game test handoff and wait for the report before changing code.
- `sts2mcp-tester`: how a testing agent with the game and STS2MCP runs a handoff: set up with the game console, act and observe with STS2MCP, cut logs per case, write the report.
- `tools/gamelog.py`: cuts `godot.log` per test case and redacts Steam IDs and OS user names.
- Templates: `AGENTS.md`, patch register, real-game handoff, checker configs, CI workflow for mod repositories.

**CI**: unit tests, self-checks and both sample builds on Ubuntu and Windows.

**Known limitations**

- The C# code compiles against game v0.115.0, RitsuLib 0.6.18 and BaseLib 3.4.10 but **has not run in the real game**.
- Windows support is verified in CI (PowerShell 7); Windows PowerShell 5.1 and the Visual Studio / Rider experience are untested.
- Official STS2MCP releases lag behind the game; newer game builds need a community-fixed build. Game console commands come from community sources; the in-game `help` is authoritative.
- The checker works on text, not a full C# parse; see "Known limitations" in the README.
