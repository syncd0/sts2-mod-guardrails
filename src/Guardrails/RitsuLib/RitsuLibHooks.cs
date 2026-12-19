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
/// 每个补丁类用独立的补丁器：任何一个目标失败，RitsuLib 回滚这个补丁器装上的全部目标。
/// </summary>
internal sealed partial class HookSpec
{
	/// <summary>常规补丁：目标在补丁类的 GetTargets() 里声明。</summary>
	public static HookSpec Of<TPatch>() where TPatch : IPatchMethod
		=> new(typeof(TPatch), () =>
		{
			ModPatcher patcher = RitsuLibFramework.CreatePatcher(Guardrails.ModId, typeof(TPatch).Name);
			patcher.RegisterPatch<TPatch>();
			return patcher.PatchAll();
		});

	/// <summary>
	/// 动态补丁：目标要在运行时才能确定（例如一个方法的全部重载、编译器生成的 lambda）。
	/// build 往构建器里添加目标；任何一个必需目标失败都会整体回滚。
	/// 补丁方法用 <see cref="DynamicPatchBuilder.FromMethod"/> 引用，并且应当定义在 TOwner 里。
	/// </summary>
	public static HookSpec Dynamic<TOwner>(Action<DynamicPatchBuilder> build)
		=> new(typeof(TOwner), () =>
		{
			ModPatcher patcher = RitsuLibFramework.CreatePatcher(Guardrails.ModId, typeof(TOwner).Name);
			DynamicPatchBuilder builder = new(Guardrails.ModId + "." + typeof(TOwner).Name);
			build(builder);
			if (builder.Patches.Count == 0)
			{
				Guardrails.Logger.Error($"动态补丁 {typeof(TOwner).Name} 没有找到任何目标方法。");
				return false;
			}
			return patcher.ApplyDynamicPatches(builder.Patches, rollbackOnCriticalFailure: true);
		});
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
