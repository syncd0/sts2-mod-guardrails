using System;
using System.Collections.Generic;
using System.Linq;

namespace Sts2Guardrails;

/// <summary>
/// 一个功能：一组遗物（或事件、系统）和它依赖的补丁。
///
/// 必需补丁缺任何一个，功能就被停用：
/// - <see cref="Relics"/> 里的遗物（含子类）不再进掉落池，前提是你的遗物基类在
///   IsAllowedInternal 里调用了 <see cref="Features.IsRelicActive"/>；
/// - 功能自己的代码在做「改状态的半截操作」前检查 <see cref="Features.IsEnabled"/>，停用时不做；
/// - 互相依赖的一组补丁，在补丁方法开头检查功能开关，停用时直接返回。
/// 这样不会出现「借出了遗物却收不回来」这种只生效一半、会破坏存档的状态。
///
/// 对比常见写法：每个补丁失败只记一行日志，遗物静默变成空壳或只生效一半。
/// 这是补丁越修越多的主要来源之一，因为没人知道哪个补丁其实没装上。
/// </summary>
internal sealed class Feature
{
	public Feature(string id, string displayName, Type[]? relics = null, HookSpec[]? required = null,
		HookSpec[]? optional = null, Action? onEnabled = null)
	{
		Id = id;
		DisplayName = displayName;
		OnEnabled = onEnabled;
		Relics = Array.AsReadOnly(relics?.ToArray() ?? Array.Empty<Type>());
		RequiredHooks = Array.AsReadOnly(required?.ToArray() ?? Array.Empty<HookSpec>());
		OptionalHooks = Array.AsReadOnly(optional?.ToArray() ?? Array.Empty<HookSpec>());
	}

	public string Id { get; }

	public string DisplayName { get; }

	/// <summary>本功能的遗物类型（基类或标记接口都可以，子类自动算入）。</summary>
	public IReadOnlyList<Type> Relics { get; }

	/// <summary>缺一不可的补丁。</summary>
	public IReadOnlyList<HookSpec> RequiredHooks { get; }

	/// <summary>锦上添花的补丁。装不上只记日志，不影响 <see cref="Enabled"/>。</summary>
	public IReadOnlyList<HookSpec> OptionalHooks { get; }

	/// <summary>
	/// 必需补丁齐全后执行一次的初始化，例如订阅 RitsuLib 的生命周期事件。
	/// 抛异常视同必需补丁失败，功能停用。只需要订阅事件、不需要补丁的功能也写在这里。
	/// </summary>
	public Action? OnEnabled { get; }

	/// <summary>安装前为 true（初始化期间不拦任何东西），安装后反映必需补丁是否齐全。</summary>
	public bool Enabled { get; private set; } = true;

	/// <summary>判定是否可用；可用则执行 <see cref="OnEnabled"/>。返回失败原因，成功返回 null。</summary>
	internal string? Evaluate()
	{
		HookSpec[] missing = RequiredHooks.Where(h => !PatchHost.IsInstalled(h.PatchType)).ToArray();
		if (missing.Length > 0)
		{
			Enabled = false;
			return "缺少补丁：" + string.Join("、", missing.Select(h => h.Name));
		}
		try
		{
			OnEnabled?.Invoke();
		}
		catch (Exception ex)
		{
			Enabled = false;
			Guardrails.Logger.Error($"功能「{DisplayName}」初始化失败：{ex}");
			return "初始化失败：" + ex.Message;
		}
		Enabled = true;
		return null;
	}
}

/// <summary>功能表的安装与查询。</summary>
internal static class Features
{
	/// <summary>
	/// 内置功能：局内状态复位（<see cref="RunScope"/>）。功能表里必须有一项用这个 Id，
	/// 用适配目录提供的 <c>GuardrailsRitsuLib.RunScopeFeature()</c> 或 <c>GuardrailsHarmony.RunScopeFeature()</c>。
	/// </summary>
	public const string RunScopeId = "guardrails.run-scope";

	/// <summary>给适配目录用：用指定的复位补丁构造局内状态复位功能。</summary>
	internal static Feature RunScopeFeature(HookSpec resetHook)
		// 失败时没有任何功能可以停用来补救（状态可能跨局残留），只能在日志里报错。
		=> new(RunScopeId, "对局状态复位", required: new[] { resetHook });

	private enum InstallState
	{
		NotStarted,
		Installing,
		Succeeded,
		Failed,
	}

	private static InstallState _state; // guardrails:global 启动时安装一次

	private static bool _blockedLogged;

	private static FeatureRegistry? _registry; // guardrails:global 启动时安装一次

	private static readonly Dictionary<Type, bool> RelicActiveCache = new();

	public static IReadOnlyList<Feature> All => _registry?.All ?? Array.Empty<Feature>();

	/// <summary>
	/// 安装全部补丁并判定各功能是否可用。在模组初始化时调用一次。
	/// 功能 Id 重复、补丁类冲突、缺少局内状态复位功能，都会直接抛异常（开发期就能发现）。
	/// 抛异常之后不能重试：<see cref="IsEnabled"/> 和 <see cref="IsRelicActive"/> 一律返回 false，
	/// 即使调用方吞掉了异常，依赖补丁的内容也不会在没有补丁的情况下出现。
	/// </summary>
	public static void InstallAll(IEnumerable<Feature> features)
	{
		if (_state != InstallState.NotStarted)
			throw new InvalidOperationException("Features.InstallAll 只能调用一次");
		_state = InstallState.Installing;
		try
		{
			InstallCore(features);
			_state = InstallState.Succeeded;
			Observation.Emit("installed", count: PatchHost.InstalledCount);
		}
		catch
		{
			_state = InstallState.Failed;
			Observation.Emit("installed", ok: false);
			throw;
		}
	}

	private static void InstallCore(IEnumerable<Feature> features)
	{
		List<Feature> list = features.ToList();
		if (list.All(f => f.Id != RunScopeId))
		{
			throw new InvalidOperationException(
				"功能表里缺少局内状态复位功能：加上 GuardrailsRitsuLib.RunScopeFeature() 或 GuardrailsHarmony.RunScopeFeature()");
		}
		_registry = new FeatureRegistry(list);

		foreach (HookSpec hook in _registry.Hooks)
			PatchHost.Install(hook);

		List<string> disabled = new();
		foreach (Feature feature in _registry.All)
		{
			string? failure = feature.Evaluate();
			Observation.Emit("feature", feature.Id, failure == null);
			if (failure != null)
				disabled.Add($"{feature.DisplayName}（{failure}）");
		}
		if (disabled.Count == 0)
		{
			Guardrails.Logger.Info($"补丁安装完成：{_registry.All.Count} 个功能全部可用，共 {PatchHost.InstalledCount} 个补丁类。");
		}
		else
		{
			Guardrails.Logger.Error($"以下 {disabled.Count} 个功能因补丁安装失败被停用（多半是游戏更新导致，请把日志发给作者）：\n  - "
				+ string.Join("\n  - ", disabled));
		}
	}

	/// <summary>按 Id 查询功能是否可用。Id 写错会抛异常；安装失败后总是 false。</summary>
	public static bool IsEnabled(string featureId)
		=> _state != InstallState.Failed
			&& (_registry ?? throw new InvalidOperationException("Features.InstallAll 还没有调用")).Get(featureId).Enabled;

	/// <summary>
	/// 该遗物所属的所有功能是否都可用。不属于任何功能的遗物总是可用。在遗物基类的 IsAllowedInternal 里调用。
	/// <see cref="InstallAll"/> 没有成功完成时一律返回 false：这时不知道哪些遗物依赖哪些补丁，只能全部拦下。
	/// </summary>
	public static bool IsRelicActive(Type relicType)
	{
		if (_state != InstallState.Succeeded)
		{
			if (!_blockedLogged)
			{
				_blockedLogged = true;
				Guardrails.Logger.Error($"功能表没有安装成功（{_state}），本模组的遗物都不会进入掉落池。Features.InstallAll 没有调用，或者抛了异常（往上找日志）。");
			}
			return false;
		}
		lock (RelicActiveCache)
		{
			if (RelicActiveCache.TryGetValue(relicType, out bool cached))
				return cached;
			bool active = All.Where(f => f.Relics.Any(r => r.IsAssignableFrom(relicType))).All(f => f.Enabled);
			RelicActiveCache[relicType] = active;
			return active;
		}
	}
}

/// <summary>校验功能 Id，按首次登记的顺序收集补丁。共享同一补丁的功能各自独立判定。</summary>
internal sealed class FeatureRegistry
{
	private readonly Dictionary<string, Feature> _byId = new(StringComparer.Ordinal);

	internal IReadOnlyList<Feature> All { get; }

	internal IReadOnlyList<HookSpec> Hooks { get; }

	internal FeatureRegistry(IReadOnlyList<Feature> features)
	{
		All = Array.AsReadOnly(features.ToArray());
		Dictionary<string, HookSpec> names = new(StringComparer.Ordinal);
		List<HookSpec> hooks = new();
		foreach (Feature feature in All)
		{
			if (string.IsNullOrWhiteSpace(feature.Id) || !_byId.TryAdd(feature.Id, feature))
				throw new InvalidOperationException($"功能 Id 为空或重复：{feature.Id}");
			foreach (HookSpec hook in feature.RequiredHooks.Concat(feature.OptionalHooks))
			{
				// RitsuLib 按名字创建补丁器，安装结果按补丁类记录，所以同名的不同补丁不能并存。
				if (names.TryAdd(hook.Name, hook))
					hooks.Add(hook);
				else if (names[hook.Name].PatchType != hook.PatchType)
					throw new InvalidOperationException($"补丁器名称冲突：{names[hook.Name].PatchType} 和 {hook.PatchType}");
				else if (!names[hook.Name].IsSameAs(hook))
					throw new InvalidOperationException(
						$"{hook.PatchType} 登记了两份不同的补丁：每个动态补丁用自己的 TOwner 类；要共用时先存成变量，再在各功能里引用同一个 HookSpec");
			}
		}
		Hooks = hooks.AsReadOnly();
	}

	internal Feature Get(string id) => _byId.TryGetValue(id, out Feature? feature)
		? feature
		: throw new ArgumentException($"未登记的功能 Id：{id}", nameof(id));
}
