# Agent 查询游戏和框架 API

[English](#english)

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

- game 读取 STS2_REF_DIR 中的 sts2、0Harmony、GodotSharp。baselib 额外读取 BASELIB_DIR 中的 BaseLib。ritsulib 额外读取 RITSULIB_DIR 中的全部 STS2-RitsuLib*.dll，其中主程序集、Runtime 和 Shared 必须存在。系统类型优先取自 SDK 的引用程序集，与正式编译一致。可手动指定目录。inputs 记录实际读取的路径和程序集标识，程序集版本不一定等于包版本。
- search 在公开类型全名中做不区分大小写的子串搜索。describe 用区分大小写的短名或全名列出本类型声明的公开、受保护成员。overrides 沿基类查找候选钩子，不包含 object。两者都可用最后一个参数按成员名过滤（忽略大小写）。构造函数过滤用 .ctor。
- 退出码 0 表示查询成功。成员过滤后 total 可以为 0。候选类型最多返回 40 个，成员最多 80 个。比较 total 与数组长度判断是否截断，必要时缩小查询范围。退出码 1 表示找不到类型或短名有歧义，先检查输入范围或改用 candidates 中的全名。退出码 2 表示参数、依赖或基类解析有问题，先修复环境。
- search、describe 和 overrides 只覆盖所选 DLL 的元数据。缺失的间接引用可能导致签名信息不完整。以目标项目编译验证可调用性，以源码和实机验证触发时机、存档和联机行为。

## 查找符号对 Mod 源码的影响

```text
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll game impact AbstractModel AfterCombatEnd --source path/to/Relic.cs
dotnet tools/api/bin/Release/net9.0/Guardrails.Api.dll baselib impact BaseLib.Abstracts.CustomRelicModel --source sample-baselib/SampleBaseLibMod.cs --source path/to/Linked.cs
```

- 回答基于 Roslyn 在同一编译中解析出的 C# 符号。TYPE 采用区分大小写的短名或全名，涵盖当前游戏和框架范围的公开类型，以及所给 Mod 源码中声明的类型。使用 ASSEMBLY::TYPE 可限定程序集，当前源码的程序集名为 Query。
- MEMBER 可省略。指定成员时，使用声明该成员的类型和区分大小写的精确名称。构造函数用 .ctor，有重载时会返回 ambiguous 及候选的 documentationId。把对应的 ID 作为 MEMBER 再查询即可选中一个重载。PowerShell 或 bash 中用引号包住含括号或空格的参数。
- 每个参与此次编译的 C# 文件用一个 --source 指定。也可用 --sources-json - 从标准输入读取 UTF-8 JSON 路径数组，避免 Windows 命令行长度限制。工程链接的外部文件也传入实际路径。按需用 --reference 追加已存在的 DLL，用 --define 传入 C# 预处理符号，用 --using 传入全局 using 的命名空间（通过 agent.py 调用时会从 .csproj 自动读取）。路径相对当前终端目录。分析采用 .NET 9 和 C# 13，可传入已有的生成文件和全局 using。工具读取这些文件和 DLL 元数据，不求值 .csproj，不运行 MSBuild、源码生成器或 Mod。
- references 给出解析到该符号的显式引用和覆盖声明。最多列 100 处，total 是总数，files 列全每个文件的引用数。行列为从 1 开始的物理位置，结束列为开区间。candidates（最多 40 处）包含编译器无法唯一绑定到该符号的用法，例如涉及重载的 nameof。相同拼写的无关符号或字符串不会进入结果。
- ok 表示所给源码和引用没有编译错误。incomplete_compilation（退出码 2）仍返回已绑定的引用和最多 50 条编译错误。比较 errorTotal 与 diagnostics 长度可判断是否截断。结果只覆盖选定文件和当前预处理分支，动态调用、反射与 Harmony 字符串目标、隐式转换、接口实现关系和运行时分派需要其他验证。

## 示例任务：添加一个共享遗物

1. BaseLib 3.4.10 的 [CustomRelicModel 构造函数](https://github.com/Alchyr/BaseLib-StS2/blob/549bda652283239814fa4c5497bd33a8f5595fdf/Abstracts/CustomRelicModel.cs#L6-L11) 默认调用 AddModel。[AddModel](https://github.com/Alchyr/BaseLib-StS2/blob/549bda652283239814fa4c5497bd33a8f5595fdf/Patches/Content/ContentPatches.cs#L52-L73) 读取 PoolAttribute 并验证池类型。参考 [BaseLib 示例](../../sample-baselib/SampleBaseLibMod.cs)，检查继承的池标记，避免重复登记。
2. RitsuLib 0.6.18 的 [RegisterRelic](https://github.com/BAKAOLC/STS2-RitsuLib/blob/8fa4483ca6b602ba81af4df5fc3ba0014ed1a75c/src/Content/ModContentRegistry.cs#L451-L506) 有四个重载，池类型在前。沿用[现有示例](../../sample/SampleMod.cs)的 LegacyIdRegistration 时应保留旧 ID 映射。
3. 查询对应基类的 overrides，确认签名，再改代码。运行原工程的检查、编译和实机用例。报告时区分查到的 API、编译通过和实际观察到的行为。

默认版本的集成测试在完成上述初始化和构建后执行 `python -I tests/api_queries.py`（macOS 可用 python3）。

## English

Reads the metadata of local game and framework assemblies with the Roslyn that ships with the .NET 9 SDK. It never runs the game, a mod or MSBuild. Set up and build with the commands above, then query:

- `search TEXT` finds public types by substring, `describe TYPE [MEMBER]` lists declared signatures and overloads, `overrides TYPE [MEMBER]` lists overridable members including inherited ones. At most 40 types or 80 members are shown; compare with `total`.
- `impact TYPE [MEMBER] --source FILE ...` finds references and overrides in mod sources. At most 100 references are listed and `files` covers every file. Pass `--reference`, `--define` and `--using` to match the real build. For overloads, query again with the returned `documentationId`.
- Exit code 0 is success, 1 is not found or ambiguous, 2 is a problem with arguments, assemblies or compilation.

Compile the mod to confirm that a call works. Check triggering, saves and multiplayer in the real game.
