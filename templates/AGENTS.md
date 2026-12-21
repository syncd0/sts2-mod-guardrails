# AGENTS.md：<模组名> 工程约束

给后续迭代本仓库的开发者和 AI agent。改代码或本地化之前先读完。

## 1. 每次改完必跑

```bash
python3 -I tools/guardrails.py check      # 静态护栏：本地化、补丁登记、ID 清单、危险写法
tools/build.sh .                          # 编译（不需要游戏）
```

有「错误」不能交付。「警告」要么修掉，要么在代码行上写 `// guardrails:allow <规则名> <理由>`。
发布新版本后运行 `python3 -I tools/guardrails.py snapshot` 并提交 `guardrails-ids.json`。它拒绝写入时，先看列出的丢失项是不是已经发布过，不要直接加 `--allow-removals`。

## 2. 不要做的事

- **不要改已发布模型的类名或命名空间**，不要删 `[SavedProperty]` 成员：它们决定 ModelId 和存档字段，改了旧存档读不出、联机对不上。
- **不要在本机跑不了游戏的情况下，凭猜测改与游戏行为相关的代码。** 写实机测试交接（`templates/real-game-handoff.md`），等回报。测试者用 STS2MCP 时，它读不到日志和存档字段：要验证的内部状态先打日志，再写进用例的「日志关键字」。
- **不要直接打补丁。** 先查原生钩子和框架（RitsuLib 的事件接口，或 BaseLib 的 `Hooks/` 接口），都不行再登记到 `docs/patch-register.md`、写进功能表。
- **（BaseLib 模组）不要调 Harmony 的 `PatchAll`。** 它不看补丁分类，会把已登记进功能表的补丁再装一遍。旧补丁用 `TryPatchAll`。
- **（BaseLib 模组）不要给已发布的 `SavedSpireField` 改持有者类型或名字**，新字段名要带模组前缀（存档键不含模组 Id，容易撞名）。
- **（BaseLib 模组）不要改根命名空间。** 迁移旧模组、旧 ID 对不上时，用 `[CustomID("旧ID")]` 钉住（不被继承，每个类单独写）。
- **不要用 `System.Random`。** 用 `RunState.Rng`、`Player.PlayerRng` 等游戏 RNG，否则联机各端结果不同。
- **不要用 `player.GetRelic<T>()` 判断持有。** 用 `player.ActiveRelic<T>()`，跳过已融化的副本。
- **不要用裸 `bool` 做防重入。** 用 `HookLatch`，并在战斗开始时 `Reset`；不要在同一个钩子里先 `Reset` 再 `TryEnter`，那等于没锁。
- **不要写 `async void` 的补丁方法。** Harmony 不会等它。需要在异步方法完成后执行的 Postfix，接 `ref Task __result` 并包一层。
- **不要吞异常。** 至少记日志；会改状态的半截操作失败时要能回滚或停用功能。
- **不要在各处手写遗物类型名单**（`is not (A or B or C)`）。在遗物基类上加虚属性（`CanBeSold`、`CanBeTraded`……），子类覆写。

## 3. 必须做的事

- 只在一局内有意义的静态字段，在同一个文件里用 `RunScope.Register` 登记清理。
- await 之后先用 `RunScope.IsCurrent(runState)` 确认对局没被替换（回主菜单、读档、重连）。
- 可配置的概率和开关在联机（`Players.Count > 1`）时用固定默认值，避免各端配置不同。
- （BaseLib 模组）卡牌、遗物、药水基类上写 `[Pool(typeof(...))]`；`SavedSpireField` 声明为 `static`。
- 本地化：每种语言的键完全一致，BBCode 标签成对。
- 遗物持有每实例状态（锁、缓存）时，在 `DeepCloneFields` 里重建，克隆体不能和原件共用。

## 4. 判断不了的时候

现象是玩法特性还是缺陷，判断不了时先向作者说明触发条件和现有行为，等作者决定。可以先做只读排查和复现测试。

## 5. 子代理协作（可选）

- 主代理先写好共享接口和文件分工，再派子代理，避免两个子代理改同一个文件。
- 照模板的批量机械改动，写脚本做通常比派子代理更省、更稳。
- 子代理的成果由主代理编译、跑护栏检查后再合入。
