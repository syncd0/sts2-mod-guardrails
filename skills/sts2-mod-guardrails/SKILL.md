---
name: sts2-mod-guardrails
description: 写、改、审查《杀戮尖塔 2》（Slay the Spire 2 / STS2）模组时使用，尤其是用 RitsuLib 和 Harmony 补丁的 C# 模组。覆盖打补丁前的判断顺序、存档与 ModelId 兼容、联机确定性、局内静态状态、重入锁、补丁失败时的功能停用，以及如何运行静态护栏检查。新增或修改遗物、卡牌、能力、事件、补丁、本地化时都应先读。
---

# STS2 模组护栏

目标：防止模组在多轮迭代后变成「补丁修补丁、静默失效、bug 越修越多」的状态。下面每条都来自真实模组里反复出现的问题。

## 开始之前

1. 找到仓库里的 `guardrails.json`（没有就从本仓库 `templates/guardrails.json` 复制一份）和 `AGENTS.md`。
2. 运行一次检查，记下改动前已有的问题，避免把旧问题算到自己头上：
   ```bash
   python3 -I <guardrails>/tools/guardrails.py check --config guardrails.json
   ```

## 打补丁之前：按顺序问

1. **原生钩子**：模型类（遗物、卡牌、能力）上有没有可以 override 的方法？
2. **RitsuLib**：有没有事件、监听接口或注册 API？RitsuLib 源码带中英文指南，`STS2_FETCH_SOURCES=1 source tools/env.sh` 可下载到本地查。
3. **已有补丁**：是不是在给另一个补丁打补丁？是的话先合并。

都不行才打补丁。补丁类实现 `IPatchMethod`，方法名必须是 `Prefix` / `Postfix` / `Transpiler` / `Finalizer`（RitsuLib 按名字找，不看特性）。
**先**在 `docs/patch-register.md` 登记理由，**再**写进功能表 `Feature(required: ...)`。一个补丁类只放一套逻辑，两个目标逻辑不同就拆成两个类。

补丁装不上时怎么办，在功能表里决定：必需补丁缺失 → 整个功能停用（遗物不进池、事件不注入）；可选补丁缺失 → 只降级。
不要让补丁失败只留一行日志，那会产生「只生效一半」的遗物，进而破坏存档。

## 不能凭猜测判断的事

本机通常只有**引用程序集**（只有签名、没有方法体），不能从它推断游戏行为。
- RitsuLib 的运行库有方法体，可以反编译核实它自己的行为。
- sts2-sim 是社区移植的单人模拟器，只能当旁证，联机、动作队列、存档细节查不到。
- 需要实机确认的东西，用 `real-game-handoff` skill 写交接文档，**等回报再改代码**。不要先改了再说。

## 硬性约束

| 约束 | 原因 | 检查规则 |
|---|---|---|
| 已发布模型不改类名、命名空间，不删 `[SavedProperty]` | 决定 ModelId 和存档字段 | `id-manifest` |
| 迁移到 RitsuLib 时用 `LegacyIdRegistration` 保住旧 ID | RitsuLib 默认给 ID 加模组前缀 | 启动自检 `Verify()` |
| 不用 `System.Random` | 联机各端结果不同 | `nondeterministic-random` |
| 用 `ActiveRelic<T>()` 代替 `GetRelic<T>()` | 后者可能命中已融化的副本 | `melted-relic-lookup` |
| 局内静态字段用 `RunScope.Register` 登记，写在同一文件 | 状态带进下一局 | `static-state` |
| 防重入用 `HookLatch`，在战斗边界 `Reset`，克隆时重建 | 裸 bool 卡住后遗物永久失效 | — |
| 补丁方法不写 `async void` | Harmony 不等待，异常丢失 | `async-void-hook` |
| 不写空 catch | 失败被静默吞掉 | `empty-catch` |
| 本地化各语言键一致、BBCode 配对 | 缺键显示原始键名 | `loc-keys` `loc-bbcode` |
| 联机时可配置项用固定默认值 | 各端配置不同会分歧 | — |
| await 之后用 `RunScope.IsCurrent(runState)` 确认对局没换 | 回主菜单、读档后继续执行会改错对局 | — |

复用代码在本仓库 `src/Guardrails/`（源码形式，复制进工程，全部 internal），用法见 `sample/SampleMod.cs`。

## 收尾

1. 再跑一次 `guardrails.py check`，新增的问题必须修掉，或在代码行上写 `// guardrails:allow <规则> <理由>`。
2. `tools/build.sh .` 编译通过。
3. 涉及游戏行为的改动，附实机测试交接。
4. 发布后运行 `guardrails.py snapshot`，提交新的 ID 清单。
