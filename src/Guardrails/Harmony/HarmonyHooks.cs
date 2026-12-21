using System;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using MegaCrit.Sts2.Core.Runs;

namespace Sts2Guardrails;

/// <summary>
/// Harmony 适配：BaseLib 模组和直接用 Harmony 的模组都用这个。
///
/// 补丁类就是普通的 Harmony 补丁类（[HarmonyPatch] 特性声明目标，[HarmonyPrefix] 等特性或同名方法），
/// 但多加一个 <c>[HarmonyPatchCategory(GuardrailsHarmony.Category)]</c>，然后登记进功能表：
/// <code>
/// [HarmonyPatch(typeof(CreatureCmd), nameof(CreatureCmd.Heal), MethodType.Async)]
/// [HarmonyPatchCategory(GuardrailsHarmony.Category)]
/// internal static class MyHealPatch { static void Postfix(...) { ... } }
///
/// new Feature("my-feature", "我的功能", required: new[] { HookSpec.Harmony(typeof(MyHealPatch)) })
/// </code>
///
/// 为什么要分类：BaseLib 的 <c>TryPatchAll</c> 和 Harmony 的 <c>PatchAllUncategorized</c> 默认跳过带分类的补丁类，
/// 这样已有模组可以继续用它们批量安装旧补丁，只把需要「装不上就停用功能」的补丁逐个迁到功能表，
/// 不会被装两次。（注意：Harmony 的 <c>PatchAll</c> 不看分类，会把它们也装上。用了功能表就别再调 PatchAll。）
///
/// 和 TryPatchAll 的区别：TryPatchAll 对每个类 try/catch，失败只记日志；而一个类有多个目标时，
/// 前面已装上的目标不会被撤销，补丁就只装上了一半。这里每个补丁类用独立的 Harmony 实例，
/// 任何一个目标失败就把这个实例装上的全部撤销。
/// </summary>
internal sealed partial class HookSpec
{
	/// <summary>
	/// Harmony 补丁类：目标由类上的 [HarmonyPatch] 特性声明。
	/// 参数是 Type 而不是泛型：Harmony 补丁类通常是 static 类，static 类不能当泛型参数。
	/// </summary>
	public static HookSpec Harmony(Type patchType)
		=> new(patchType, () => GuardrailsHarmony.InstallClass(patchType), nameof(Harmony));
}

/// <summary>Harmony / BaseLib 模组的内置功能和安装逻辑。</summary>
internal static class GuardrailsHarmony
{
	/// <summary>受功能表管理的补丁类的 Harmony 分类。TryPatchAll / PatchAllUncategorized 会跳过它们。</summary>
	public const string Category = "guardrails";

	/// <summary>局内状态复位功能，放进功能表。</summary>
	public static Feature RunScopeFeature() => Features.RunScopeFeature(HookSpec.Harmony(typeof(RunScopeResetHarmonyPatch)));

	internal static bool InstallClass(Type patchType)
	{
		HarmonyLib.Harmony harmony = new($"{Guardrails.ModId}.{patchType.Name}");
		try
		{
			List<MethodInfo>? replaced = harmony.CreateClassProcessor(patchType).Patch();
			if (replaced == null || replaced.Count == 0)
			{
				Guardrails.Logger.Error($"补丁 {patchType.Name} 没有任何目标：检查类上的 [HarmonyPatch] 特性。");
				return false;
			}
			return true;
		}
		catch (Exception ex)
		{
			// 撤销这个补丁类已经装上的目标，避免只装上一半。
			try
			{
				harmony.UnpatchAll(harmony.Id);
			}
			catch (Exception undo)
			{
				Guardrails.Logger.Error($"补丁 {patchType.Name} 回滚失败，部分目标可能仍在生效：{undo}");
			}
			Guardrails.Logger.Error($"补丁 {patchType.Name} 安装失败，已回滚：{ex}");
			return false;
		}
	}
}

/// <summary>在 RunManager.InitializeShared 开头清理上一局的静态状态。</summary>
[HarmonyPatch(typeof(RunManager), "InitializeShared")] // 非公开方法，不能用 nameof
[HarmonyPatchCategory(GuardrailsHarmony.Category)]
internal static class RunScopeResetHarmonyPatch
{
	[HarmonyPrefix]
	private static void Prefix()
	{
		RunScope.ResetAll("对局初始化");
	}
}
