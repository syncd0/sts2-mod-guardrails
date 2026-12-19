using System;
using System.Collections.Generic;
using System.Linq;

namespace Sts2Guardrails;

/// <summary>
/// 一个补丁类的登记信息：补丁类的类型，加上「把它装上」的方法。
///
/// 具体怎么装由适配目录提供（partial 类的静态工厂方法）：
/// - RitsuLib/：<c>HookSpec.Of&lt;TPatch&gt;()</c>、<c>HookSpec.Dynamic&lt;TOwner&gt;(...)</c>；
/// - Harmony/：<c>HookSpec.Harmony(typeof(TPatch))</c>。
/// 安装方法要么把补丁类的全部目标装上并返回 true，要么回滚已装上的部分并返回 false（或抛异常）。
/// </summary>
internal sealed partial class HookSpec
{
	private readonly Func<bool> _install;

	private HookSpec(Type patchType, Func<bool> install)
	{
		PatchType = patchType;
		_install = install;
	}

	public Type PatchType { get; }

	public string Name => PatchType.Name;

	internal bool Install() => _install();
}

/// <summary>
/// 安装补丁并记录结果。每个补丁类独立安装：一个补丁类的所有目标要么全部装上，要么全部回滚，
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
			ok = hook.Install();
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
