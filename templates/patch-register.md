# <模组名> 补丁登记表

> 这是模组的**唯一补丁清单**：代码里每个补丁类都必须以 `类名` 的形式出现在这里（`guardrails.py` 的 `patch-undocumented` 规则会检查）。
> 新增补丁必须先登记，写明为什么原生钩子和框架（RitsuLib / BaseLib）都做不到。

## 0. 先问三个问题，再打补丁

1. **原生钩子**：遗物、卡牌、能力类上有没有可以 override 的方法？（`AfterCombatEnd`、`ModifyDamageMultiplicative`、`TryModifyKeywordsInCombat`……）
2. **框架**：RitsuLib 有没有事件或接口？（`RelicObtainedEvent`、`IHealHookListener`、内容注册、配置页……）BaseLib 的 `Hooks/` 下有没有钩子接口？（`IHealAmountModifier`、`IMaxHandSizeModifier`……）
3. **已有补丁**：是不是在给另一个补丁打补丁？如果是，先合并或删掉前一个。

三个都不行才打补丁，并且在下表写清楚「为什么」，以及装不上时怎么办。

## 1. 结局代号（接手旧模组、做补丁审计时用）

| 代号 | 含义 |
|---|---|
| 删 | 补丁删除，功能不变（补丁本来是空操作，或者修的是已被删除的旧机制） |
| 原生 | 改用游戏原生的可覆写钩子 |
| 框架 | 改用框架提供的扩展点（RitsuLib 的事件或接口，或 BaseLib `Hooks/` 下的钩子接口） |
| 并 | 与其他补丁合并成一个，执行顺序写在代码里，不再靠 Harmony 优先级 |
| 留·必需 | 保留。装不上时，它所属的功能整体停用 |
| 留·可选 | 保留。装不上只记日志，功能降级 |

## 2. 登记表

| 补丁类 | 目标方法 | 结局 | 功能 | 为什么原生钩子和框架（RitsuLib / BaseLib）做不到 | 实机验证点 |
|---|---|---|---|---|---|
| `RunScopeResetPatch`（BaseLib / Harmony 模组对应 `RunScopeResetHarmonyPatch`） | `RunManager.InitializeShared` Prefix | 留·必需 | 对局状态复位 | `RunManager` 不是模型类，原生 override 够不着；RitsuLib 的 `RunStartedEvent` 在初始化之后才发出，太晚；BaseLib 没有对局生命周期事件 | 新开局、读档后日志有「局内状态已清理」 |
| `<补丁类>` | `<类.方法>` <Prefix/Postfix> | <代号> | <功能> | <依据：查过哪些钩子、为什么不行；推断的要写「推断」> | <怎么在游戏里确认它生效> |
