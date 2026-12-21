using System;
using MegaCrit.Sts2.Core.Runs;
using STS2RitsuLib;
using STS2RitsuLib.Patching.Builders;
using STS2RitsuLib.Patching.Core;
using STS2RitsuLib.Patching.Models;

namespace Sts2Guardrails;

/// <summary>
/// RitsuLib 适配：用 RitsuLib 的补丁器安装补丁。
///
/// 补丁类实现 RitsuLib 的 <see cref="IPatchMethod"/>，补丁方法必须命名为
/// Prefix / Postfix / Transpiler / Finalizer：RitsuLib 按名字查找，不看 [HarmonyPrefix] 等特性。
/// 同一个补丁类的所有目标共用这几个方法，所以「两个目标、两套逻辑」必须拆成两个类。
/// 每个补丁类用独立的补丁器：任何一个目标失败，这个补丁器装上的全部目标都会回滚。
///
/// 不能只看 RitsuLib 的返回值：PatchAll 只在关键补丁失败时返回 false。没有任何目标、IsCritical 为 false 的目标失败、
/// 标了 IgnoreIfMissing 的目标全都找不到，它都返回 true。所以这里另外核对实际装上的个数（见 Confirm）。
/// 「这个补丁可有可无」要写在功能表的 optional 里，不要写在 IsCritical 里。
/// </summary>
internal sealed partial class HookSpec
{
	/// <summary>常规补丁：目标在补丁类的 GetTargets() 里声明。</summary>
	public static HookSpec Of<TPatch>() where TPatch : IPatchMethod
		=> new(typeof(TPatch), () =>
		{
			ModPatcher patcher = RitsuLibFramework.CreatePatcher(Guardrails.ModId, typeof(TPatch).Name);
			patcher.RegisterPatch<TPatch>();
			bool ok = patcher.PatchAll();
			// 关键补丁通过、但有目标没装上，只可能是标了 IgnoreIfMissing 的目标不存在（例如同一个方法在新旧版本里名字不同）。
			return Confirm(patcher, typeof(TPatch).Name, ok, patcher.RegisteredPatchCount, mayIgnoreMissing: TPatch.IsCritical);
		}, nameof(Of));

	/// <summary>
	/// 动态补丁：目标要在运行时才能确定（例如一个方法的全部重载、编译器生成的 lambda）。
	/// build 往构建器里添加目标；任何一个目标失败都会整体回滚。
	/// 补丁方法用 <see cref="DynamicPatchBuilder.FromMethod"/> 引用，并且应当定义在 TOwner 里。
	/// 每个动态补丁用自己的 TOwner；几个功能共用一个动态补丁时，先存成变量，再引用同一个 HookSpec。
	/// </summary>
	public static HookSpec Dynamic<TOwner>(Action<DynamicPatchBuilder> build)
		=> new(typeof(TOwner), () =>
		{
			ModPatcher patcher = RitsuLibFramework.CreatePatcher(Guardrails.ModId, typeof(TOwner).Name);
			DynamicPatchBuilder builder = new(Guardrails.ModId + "." + typeof(TOwner).Name);
			build(builder);
			bool ok = patcher.ApplyDynamicPatches(builder.Patches, rollbackOnCriticalFailure: true);
			return Confirm(patcher, typeof(TOwner).Name, ok, builder.Patches.Count, mayIgnoreMissing: false);
		});

	/// <summary>核对目标是否真的装上了；没有就回滚。</summary>
	private static bool Confirm(ModPatcher patcher, string name, bool ok, int expected, bool mayIgnoreMissing)
	{
		int applied = patcher.AppliedPatchCount;
		if (ok && applied > 0 && applied == expected)
			return true;
		if (ok && applied > 0 && mayIgnoreMissing)
		{
			Guardrails.Logger.Warn($"补丁 {name}：{expected} 个目标里有 {expected - applied} 个不存在，因为标了 IgnoreIfMissing 而跳过。");
			return true;
		}
		Guardrails.Logger.Error(expected == 0
			? $"补丁 {name} 没有任何目标方法。"
			: $"补丁 {name} 只装上了 {applied}/{expected} 个目标，已全部撤销（具体原因见上面 RitsuLib 的日志）。");
		patcher.UnpatchAll();
		return false;
	}
}

/// <summary>RitsuLib 模组的内置功能。</summary>
internal static class GuardrailsRitsuLib
{
	/// <summary>局内状态复位功能，放进功能表。</summary>
	public static Feature RunScopeFeature() => Features.RunScopeFeature(HookSpec.Of<RunScopeResetPatch>());
}

/// <summary>在 RunManager.InitializeShared 开头清理上一局的静态状态。</summary>
internal sealed class RunScopeResetPatch : IPatchMethod
{
	public static string PatchId => "guardrails_run_scope_reset";

	public static string Description => "对局初始化前清理上一局的静态状态";

	public static ModPatchTarget[] GetTargets() => new[]
	{
		PatchTarget.Method<RunManager>("InitializeShared"),
	};

	public static void Prefix()
	{
		RunScope.ResetAll("对局初始化");
	}
}
