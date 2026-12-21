---
name: sts2-mod-guardrails
description: 写、改、审查《杀戮尖塔 2》（Slay the Spire 2 / STS2）模组时使用，尤其是用 RitsuLib 或 BaseLib（BaseLib-StS2）加 Harmony 补丁的 C# 模组。覆盖打补丁前的判断顺序、存档与 ModelId 兼容、联机确定性、局内静态状态、重入锁、补丁失败时的功能停用，以及如何运行静态护栏检查。新增或修改遗物、卡牌、能力、事件、补丁、本地化时都应先读。
---

# STS2 模组护栏

目标：防止模组在多轮迭代后变成「补丁修补丁、静默失效、bug 越修越多」的状态。下面每条都来自真实模组里反复出现的问题。

## 开始之前

已连接 [Guardrails MCP](../../tools/mcp/README.md) 时先调用 get_project_context 和 check_mod。查看返回的 status、result 和实际工具列表。未授权构建与写入时不要自行修改客户端权限。

完整工具见 [Agent 迭代指南](../../tools/agent.md)。用 `python3 -I <guardrails>/tools/agent.py context --config guardrails.json` 确认源码范围，用 check 保存前后诊断。重构前用 impact 检查引用，分析不完整时不要判定没有调用者。部署限于已初始化的隔离测试目录，运行后用 observe 和 gamelog.py diagnose 核对证据。没有本次运行的证据时明确写未验证。

1. 先确认模组用的框架：RitsuLib，还是 BaseLib / 纯 Harmony（配置里 `"framework"` 填 `ritsulib` / `baselib` / `harmony`）。
   找到仓库里的 `guardrails.json`（没有就从本仓库 `templates/guardrails.json`（RitsuLib）或 `templates/guardrails-baselib.json`（BaseLib）复制一份）和 `AGENTS.md`。
2. 运行一次检查，记下改动前已有的问题，避免把旧问题算到自己头上：
   ```bash
   python3 -I <guardrails>/tools/guardrails.py check --config guardrails.json
   ```

3. 改 C# 前按仓库内的 [API 查询指南](../../tools/api/README.md) 核对依赖版本，用 search 找类型、describe 确认重载、overrides 找基类钩子。检查 inputs、status 和 total。缺依赖或结果截断时不要断言 API 不存在。修改后编译目标工程，实机行为另行验证。

## 打补丁之前：按顺序问

1. **原生钩子**：模型类（遗物、卡牌、能力）上有没有可以 override 的方法？
2. **框架**：
   - RitsuLib：有没有事件、监听接口或注册 API？RitsuLib 源码带中英文指南，`STS2_FETCH_SOURCES=1 source tools/env.sh` 可下载到本地查。
   - BaseLib：`Hooks/` 下有没有现成的钩子接口（如 `IHealAmountModifier`、`IMaxHandSizeModifier`）？BaseLib 源码同样用上面的命令下载。
3. **已有补丁**：是不是在给另一个补丁打补丁？是的话先合并。

都不行才打补丁。RitsuLib 模组：补丁类实现 `IPatchMethod`，方法名必须是 `Prefix` / `Postfix` / `Transpiler` / `Finalizer`（RitsuLib 按名字找，不看特性）。
BaseLib / Harmony 模组：写普通 Harmony 补丁类，加 `[HarmonyPatch(...)]` 和 `[HarmonyPatchCategory(GuardrailsHarmony.Category)]`，用 `HookSpec.Harmony(typeof(X))` 登记。非公开的游戏方法用字符串目标（`[HarmonyPatch(typeof(RunManager), "InitializeShared")]`），因为没有 publicizer 时 `nameof` 编译不过。已用功能表时不要再调 Harmony 的 `PatchAll`（它不看分类，会装两次）；旧补丁继续用 `TryPatchAll` 或 `PatchAllUncategorized`，它们会跳过带分类的类，可以逐个迁移。
**先**在 `docs/patch-register.md` 登记理由，**再**写进功能表 `Feature(required: ...)`。一个补丁类只放一套逻辑，两个目标逻辑不同就拆成两个类。

补丁装不上时怎么办，在功能表里决定：必需补丁缺失 → 整个功能停用（遗物不进池、事件不注入）；可选补丁缺失 → 只降级。
「可有可无」只写在功能表的 `optional` 里，不要把补丁类的 `IsCritical` 设成 false。每个动态补丁（`HookSpec.Dynamic<TOwner>`）用自己的 TOwner 类。
不要让补丁失败只留一行日志，那会产生「只生效一半」的遗物，进而破坏存档。

## 不能凭猜测判断的事

本机通常只有**引用程序集**（只有签名、没有方法体），不能从它推断游戏行为。
- RitsuLib 的运行库有方法体，可以反编译核实它自己的行为。
- sts2-sim 是社区移植的单人模拟器，只能当旁证，联机、动作队列、存档细节查不到。
- 需要实机确认的东西，用 `real-game-handoff` skill 写交接文档，**等回报再改代码**。不要先改了再说。本机就有游戏和 STS2MCP 时，用 `sts2-verify` skill：冷检查之后派子代理实测，同样等回报复核完再改。

## 硬性约束

| 约束 | 原因 | 检查规则 |
|---|---|---|
| 已发布模型不改类名、命名空间，不删 `[SavedProperty]` | 决定 ModelId 和存档字段 | `id-manifest` |
| 迁移到 RitsuLib 时用 `LegacyIdRegistration` 保住旧 ID | RitsuLib 默认给 ID 加模组前缀 | 启动自检 `Verify()` |
| BaseLib：不改类名和根命名空间（子命名空间可移动）；迁移旧模组用 `[CustomID("旧ID")]` 钉住旧 ID | 实现 `ICustomModel` 的类，ID 是「根命名空间第一段转大写 + `-` + 由类名推导的条目名（驼峰转大写下划线）」，`[CustomID]` 覆盖且不被继承 | `id-manifest` |
| BaseLib：卡牌、遗物、药水基类必须有 `[Pool(typeof(...))]`（可继承） | 没有的话 BaseLib 注册时抛异常（构造函数传 `autoAdd: false` 的除外，检查规则不识别，用 `guardrails:allow` 放行） | `baselib-pool-missing` |
| BaseLib：`SavedSpireField` 必须是静态字段，名字写字符串字面量（或 `nameof`、`const string`）并带模组前缀，发布后不改持有者类型和名字 | 存档键是「持有者类型短名_名字」，不含模组 Id | `baselib-saved-field` `id-manifest` |
| BaseLib：补丁类带 guardrails 分类并登记，不调 `PatchAll` | 不带分类不受功能表管理；`PatchAll` 会重复安装 | `patch-ungated` `patch-double-install` |
| 不用 `System.Random` | 联机各端结果不同 | `nondeterministic-random` |
| 用 `ActiveRelic<T>()` 代替 `GetRelic<T>()` | 后者可能命中已融化的副本 | `melted-relic-lookup` |
| 局内静态字段用 `RunScope.Register` 登记，写在同一文件 | 状态带进下一局 | `static-state` |
| 防重入用 `HookLatch`，在战斗开始时 `Reset`（不要在加锁的钩子里先 `Reset`），克隆时重建 | 裸 bool 卡住后遗物永久失效；先 `Reset` 再 `TryEnter` 等于没锁 | — |
| 补丁方法不写 `async void` | Harmony 不等待，异常丢失 | `async-void-hook` |
| 不写空 catch | 失败被静默吞掉 | `empty-catch` |
| 本地化各语言键一致、BBCode 配对 | 缺键显示原始键名 | `loc-keys` `loc-bbcode` |
| 联机时可配置项用固定默认值 | 各端配置不同会分歧 | — |
| await 之后用 `RunScope.IsCurrent(runState)` 确认对局没换 | 回主菜单、读档后继续执行会改错对局 | — |

复用代码在本仓库 `src/Guardrails/`（源码形式，复制进工程，全部 internal）：`Core/` 必须复制，再按框架加 `RitsuLib/` 或 `Harmony/`（BaseLib 用后者）。功能表里必须放 `GuardrailsRitsuLib.RunScopeFeature()` 或 `GuardrailsHarmony.RunScopeFeature()`，否则 `Features.InstallAll` 抛异常。用法见 `sample/SampleMod.cs`（RitsuLib）和 `sample-baselib/SampleBaseLibMod.cs`（BaseLib）。

## 收尾

1. 再跑一次 `guardrails.py check`，新增的问题必须修掉，或在代码行上写 `// guardrails:allow <规则> <理由>`。
2. `tools/build.sh .` 编译通过。
3. 涉及游戏行为的改动，附实机测试交接。
4. 发布后运行 `guardrails.py snapshot`，提交新的 ID 清单。它拒绝写入时先看列出的丢失项，不要直接加 `--allow-removals`：那些可能是玩家存档里的东西。
