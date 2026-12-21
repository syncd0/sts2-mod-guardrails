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

	// 安装内容完全由补丁类决定时，填适配方式的名字；由回调决定时（动态补丁）为 null。
	private readonly string? _staticKind;

	private HookSpec(Type patchType, Func<bool> install, string? staticKind = null)
	{
		PatchType = patchType;
		_install = install;
		_staticKind = staticKind;
	}

	public Type PatchType { get; }

	public string Name => PatchType.Name;

	internal bool Install() => _install();

	/// <summary>
	/// 两份登记装的是不是同一个东西。同一个补丁类写两次 <c>Of&lt;T&gt;()</c> 是同一个；
	/// 动态补丁的内容在回调里，比不出来，所以只有同一个 HookSpec 对象才算。多个功能共用动态补丁时，先存成变量再各自引用。
	/// </summary>
	internal bool IsSameAs(HookSpec other)
		=> ReferenceEquals(this, other)
			|| (PatchType == other.PatchType && _staticKind != null && _staticKind == other._staticKind);
}

/// <summary>
/// 安装补丁并记录结果。每个补丁类独立安装：一个补丁类的所有目标要么全部装上，要么全部回滚，
/// 不会只装上一半。安装结果供 <see cref="Features"/> 判断功能是否可用。
/// </summary>
internal static class PatchHost
{
	private static readonly Dictionary<Type, (HookSpec Hook, bool Ok)> Installed = new();

	public static bool IsInstalled(Type patchType) => Installed.TryGetValue(patchType, out var entry) && entry.Ok;

	public static int InstalledCount => Installed.Count(kv => kv.Value.Ok);

	public static bool Install(HookSpec hook)
	{
		if (Installed.TryGetValue(hook.PatchType, out var existing))
		{
			// 结果按补丁类记录。两个不同的补丁共用一个类时，不能把前一个的结果当成后一个的。
			return existing.Hook.IsSameAs(hook)
				? existing.Ok
				: throw new InvalidOperationException($"{hook.PatchType} 已经用另一份 HookSpec 安装过：每个动态补丁用自己的 TOwner 类");
		}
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
		Installed[hook.PatchType] = (hook, ok);
		Observation.Emit("patch", hook.PatchType.FullName ?? hook.Name, ok);
		if (!ok)
		{
			Guardrails.Logger.Error($"补丁 {hook.Name} 未能安装（目标方法可能因游戏更新而改名或改签名），把它列为必需依赖的功能会停用。");
		}
		return ok;
	}
}
