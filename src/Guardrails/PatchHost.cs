using System;
using System.Collections.Generic;
using System.Linq;
using STS2RitsuLib;
using STS2RitsuLib.Patching.Builders;
using STS2RitsuLib.Patching.Core;
using STS2RitsuLib.Patching.Models;

namespace Sts2Guardrails;

/// <summary>
/// 一个补丁类的登记信息。
///
/// 补丁类实现 RitsuLib 的 <see cref="IPatchMethod"/>，补丁方法必须命名为
/// Prefix / Postfix / Transpiler / Finalizer：RitsuLib 按名字查找，不看 [HarmonyPrefix] 等特性。
/// 同一个补丁类的所有目标共用这几个方法，所以「两个目标、两套逻辑」必须拆成两个类。
/// </summary>
internal sealed class HookSpec
{
	private readonly Func<ModPatcher, bool> _install;

	private HookSpec(Type patchType, Func<ModPatcher, bool> install)
	{
		PatchType = patchType;
		_install = install;
	}

	public Type PatchType { get; }

	public string Name => PatchType.Name;

	/// <summary>常规补丁：目标在补丁类的 GetTargets() 里声明。</summary>
	public static HookSpec Of<TPatch>() where TPatch : IPatchMethod
		=> new(typeof(TPatch), patcher =>
		{
			patcher.RegisterPatch<TPatch>();
			return patcher.PatchAll();
		});

	/// <summary>
	/// 动态补丁：目标要在运行时才能确定（例如一个方法的全部重载、编译器生成的 lambda）。
	/// build 往构建器里添加目标；任何一个必需目标失败都会整体回滚。
	/// 补丁方法用 <see cref="DynamicPatchBuilder.FromMethod"/> 引用，并且应当定义在 TOwner 里。
	/// </summary>
	public static HookSpec Dynamic<TOwner>(Action<DynamicPatchBuilder> build)
		=> new(typeof(TOwner), patcher =>
		{
			DynamicPatchBuilder builder = new(Guardrails.ModId + "." + typeof(TOwner).Name);
			build(builder);
			if (builder.Patches.Count == 0)
			{
				Guardrails.Logger.Error($"动态补丁 {typeof(TOwner).Name} 没有找到任何目标方法。");
				return false;
			}
			return patcher.ApplyDynamicPatches(builder.Patches, rollbackOnCriticalFailure: true);
		});

	internal bool Install(ModPatcher patcher) => _install(patcher);
}

/// <summary>
/// 安装补丁。每个补丁类用独立的 RitsuLib 补丁器：一个补丁类的所有目标要么全部装上，要么全部回滚，
/// 不会只装上一半。安装结果供 <see cref="Features"/> 判断功能是否可用。
/// </summary>
internal static class PatchHost
{
	private static readonly Dictionary<Type, bool> Installed = new();

	public static bool IsInstalled(Type patchType) => Installed.TryGetValue(patchType, out bool ok) && ok;

	public static int InstalledCount => Installed.Count(kv => kv.Value);

	public static bool Install(HookSpec hook)
	{
		if (Installed.TryGetValue(hook.PatchType, out bool existing))
			return existing;
		bool ok;
		try
		{
			ModPatcher patcher = RitsuLibFramework.CreatePatcher(Guardrails.ModId, hook.Name);
			ok = hook.Install(patcher);
		}
		catch (Exception ex)
		{
			Guardrails.Logger.Error($"补丁 {hook.Name} 安装异常：{ex}");
			ok = false;
		}
		Installed[hook.PatchType] = ok;
		if (!ok)
		{
			Guardrails.Logger.Error($"补丁 {hook.Name} 未能安装（目标方法可能因游戏更新而改名或改签名），把它列为必需依赖的功能会停用。");
		}
		return ok;
	}
}
