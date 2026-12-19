# 更新日志 / Changelog

## 未发布 / Unreleased

- 新增 `sts2-verify` skill：本机有游戏和 STS2MCP 的开发者，冷检查之后派 `sts2-tester` 子代理实机检查，主会话截日志、写回报、复核并整理下一步方向。
- 新增子代理定义模板 `templates/claude-agents/sts2-tester.md`（只给 STS2MCP 和只读工具）和 STS2MCP 的 MCP 配置示例 `templates/sts2mcp.mcp.json`。
- 新增 `tools/sts2_preflight.py`：开测前检查部署的 DLL 是否为刚编译的版本、是否在游戏启动后才被替换、STS2MCP 是否可连、模组是否加载。
- `sts2mcp-tester` skill 增加「作为子代理运行时」一节和固定的结果格式。

- New `sts2-verify` skill: for developers with the game and STS2MCP locally, runs cold checks, then a `sts2-tester` subagent tests in the real game; the main session cuts logs, writes the report, reviews it and lists next steps.
- New subagent template `templates/claude-agents/sts2-tester.md` (STS2MCP and read-only tools only) and example MCP config `templates/sts2mcp.mcp.json`.
- New `tools/sts2_preflight.py`: checks that the deployed DLL is the one just built and was not replaced after the game started, that STS2MCP is reachable and that the mod loaded.
- `sts2mcp-tester` gains a "running as a subagent" section with a fixed result format.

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
