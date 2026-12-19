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

	private static FeatureRegistry? _registry; // guardrails:global 启动时安装一次

	private static readonly Dictionary<Type, bool> RelicActiveCache = new();

	public static IReadOnlyList<Feature> All => _registry?.All ?? Array.Empty<Feature>();

	/// <summary>
	/// 安装全部补丁并判定各功能是否可用。在模组初始化时调用一次。
	/// 功能 Id 重复、两个不同的补丁类同名、缺少局内状态复位功能，都会直接抛异常（开发期就能发现）。
	/// </summary>
	public static void InstallAll(IEnumerable<Feature> features)
	{
		if (_registry != null)
			throw new InvalidOperationException("Features.InstallAll 只能调用一次");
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
			if (failure != null)
				disabled.Add($"{feature.DisplayName}（{failure}）");
		}
		lock (RelicActiveCache)
		{
			RelicActiveCache.Clear();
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

	/// <summary>按 Id 查询功能是否可用。Id 写错会抛异常。</summary>
	public static bool IsEnabled(string featureId)
		=> (_registry ?? throw new InvalidOperationException("Features.InstallAll 还没有调用")).Get(featureId).Enabled;

	/// <summary>该遗物所属的所有功能是否都可用。不属于任何功能的遗物总是可用。在遗物基类的 IsAllowedInternal 里调用。</summary>
	public static bool IsRelicActive(Type relicType)
	{
		lock (RelicActiveCache)
		{
			if (RelicActiveCache.TryGetValue(relicType, out bool cached))
				return cached;
			bool active = All.Where(f => f.Relics.Any(r => r.IsAssignableFrom(relicType))).All(f => f.Enabled);
			if (_registry != null)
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
		Dictionary<string, Type> names = new(StringComparer.Ordinal);
		List<HookSpec> hooks = new();
		foreach (Feature feature in All)
		{
			if (string.IsNullOrWhiteSpace(feature.Id) || !_byId.TryAdd(feature.Id, feature))
				throw new InvalidOperationException($"功能 Id 为空或重复：{feature.Id}");
			foreach (HookSpec hook in feature.RequiredHooks.Concat(feature.OptionalHooks))
			{
				// RitsuLib 按名字创建补丁器，同名的不同类型不能共享安装状态。
				if (names.TryAdd(hook.Name, hook.PatchType))
					hooks.Add(hook);
				else if (names[hook.Name] != hook.PatchType)
					throw new InvalidOperationException($"补丁器名称冲突：{names[hook.Name]} 和 {hook.PatchType}");
			}
		}
		Hooks = hooks.AsReadOnly();
	}

	internal Feature Get(string id) => _byId.TryGetValue(id, out Feature? feature)
		? feature
		: throw new ArgumentException($"未登记的功能 Id：{id}", nameof(id));
}
