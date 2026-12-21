# Agent 查询游戏和框架 API

写代码之前，先确认目标 Mod 的框架和版本。以下命令从仓库根目录执行。首次初始化会按现有环境脚本下载缺失依赖。切换版本时先设置 STS2_REFLIB_VERSION、BASELIB_VERSION 和 RITSULIB_VERSION，再重新初始化。查询工具只用 .NET 9 SDK 自带的 Roslyn 读取元数据，不执行游戏或 Mod，不需要把工具复制给玩家。

**Windows PowerShell**

```powershell
. ./tools/env.ps1
Push-Location tools/api
try { dotnet build -c Release } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw 'API build failed' }
```

**macOS / Linux（bash）**

```bash
source tools/env.sh && (cd tools/api && dotnet build -c Release)
```

在同一个终端里运行。每次查询只输出一份 JSON，构建和查询分开执行。

```text
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll game search RelicModel
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll baselib describe CustomRelicModel
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll baselib overrides CustomRelicModel AfterCombat
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll ritsulib describe ModContentRegistry RegisterRelic
```

- game 读取 STS2_REF_DIR 中的 sts2、0Harmony、GodotSharp。baselib 额外读取 BASELIB_DIR 中的 BaseLib。ritsulib 额外读取 RITSULIB_DIR 中的主程序集、Runtime 和 Shared。范围与两个示例一致，不包括所有可选模块。可手动指定目录。inputs 记录实际读取的路径和程序集标识，程序集版本不一定等于包版本。
- search 在公开类型全名中做不区分大小写的子串搜索。describe 用区分大小写的短名或全名列出本类型声明的公开、受保护成员。overrides 沿基类查找候选钩子，不包含 object。两者都可用最后一个参数按成员名过滤（忽略大小写）。构造函数过滤用 .ctor。
- 退出码 0 表示查询成功。成员过滤后 total 可以为 0。候选类型最多返回 40 个，成员最多 80 个。比较 total 与数组长度判断是否截断，必要时缩小查询范围。退出码 1 表示找不到类型或短名有歧义，先检查输入范围或改用 candidates 中的全名。退出码 2 表示参数、依赖或基类解析有问题，先修复环境。
- 查询只覆盖所选 DLL 的元数据，不加载目标工程、扩展方法上下文或其他 Mod。缺失的间接引用可能导致签名信息不完整。以目标项目编译验证可调用性，以源码和实机验证触发时机、存档和联机行为。

## 示例任务：添加一个共享遗物

1. BaseLib 3.4.10 的 [CustomRelicModel 构造函数](https://github.com/Alchyr/BaseLib-StS2/blob/549bda652283239814fa4c5497bd33a8f5595fdf/Abstracts/CustomRelicModel.cs#L6-L11) 默认调用 AddModel。[AddModel](https://github.com/Alchyr/BaseLib-StS2/blob/549bda652283239814fa4c5497bd33a8f5595fdf/Patches/Content/ContentPatches.cs#L52-L73) 读取 PoolAttribute 并验证池类型。参考 [BaseLib 示例](../../sample-baselib/SampleBaseLibMod.cs)，检查继承的池标记，避免重复登记。
2. RitsuLib 0.6.18 的 [RegisterRelic](https://github.com/BAKAOLC/STS2-RitsuLib/blob/8fa4483ca6b602ba81af4df5fc3ba0014ed1a75c/src/Content/ModContentRegistry.cs#L451-L506) 有四个重载，池类型在前。沿用[现有示例](../../sample/SampleMod.cs)的 LegacyIdRegistration 时应保留旧 ID 映射。
3. 查询对应基类的 overrides，确认签名，再改代码。运行原工程的检查、编译和实机用例。报告时区分查到的 API、编译通过和实际观察到的行为。

默认版本的集成测试在完成上述初始化和构建后执行 `python -I tests/api_queries.py`（macOS 可用 python3）。
