using System;
using System.Collections.Generic;
using MegaCrit.Sts2.Core.Models;
using STS2RitsuLib;
using STS2RitsuLib.Content;

namespace Sts2Guardrails;

/// <summary>
/// 经 RitsuLib 注册遗物和卡牌，同时保住游戏原版规则算出的 ID。
///
/// 场景：模组原来不用 RitsuLib（或用别的框架），已经有玩家存档和联机房间。RitsuLib 默认会把 ID
/// 改写成带模组前缀的格式，迁移后旧存档里的遗物就读不出来了，联机双方版本不同时 ID 也对不上。
/// 这里在注册之前先用原版规则取出旧 ID（例如 HydrochloricAcid → HYDROCHLORIC_ACID），
/// 再用 <see cref="ModelPublicEntryOptions.FromFullPublicEntry"/> 固定下来；注册完用 <see cref="Verify"/> 逐个核对。
///
/// 新模组不需要这个，直接用 RitsuLib 的默认 ID 即可。
/// ID 由类名和命名空间决定：发布之后就不要再改它们（guardrails.py 的 id-manifest 规则会检查）。
/// </summary>
internal static class LegacyIdRegistration
{
	private static readonly List<(Type Model, string LegacyEntry)> Registered = new();

	public static int RegisteredCount => Registered.Count;

	public static void RegisterRelics(Type pool, IEnumerable<Type> relics)
	{
		ModContentRegistry registry = RitsuLibFramework.GetContentRegistry(Guardrails.ModId);
		foreach (Type relic in relics)
			Register(relic, pool, entry => registry.RegisterRelic(pool, relic, entry));
	}

	public static void RegisterCard(Type pool, Type card)
	{
		ModContentRegistry registry = RitsuLibFramework.GetContentRegistry(Guardrails.ModId);
		Register(card, pool, entry => registry.RegisterCard(pool, card, entry));
	}

	private static void Register(Type model, Type pool, Action<ModelPublicEntryOptions> register)
	{
		try
		{
			// 必须在注册之前取：注册后 ModelDb.GetEntry 返回的是 RitsuLib 改写后的值。
			string legacyEntry = ModelDb.GetEntry(model);
			register(ModelPublicEntryOptions.FromFullPublicEntry(legacyEntry));
			Registered.Add((model, legacyEntry));
		}
		catch (Exception ex)
		{
			// 单个模型注册失败不能连带后面的模型一起失效。
			Guardrails.Logger.Error($"注册 {model.Name} 到 {pool.Name} 失败：{ex}");
		}
	}

	/// <summary>
	/// 启动自检：每个模型在 ModelDb 里的 ID 是否与旧版完全一致。返回不一致的个数。
	/// 不一致意味着旧存档里的这个模型读不出来、联机双方 ID 对不上，应当作严重错误处理。
	/// </summary>
	public static int Verify()
	{
		int mismatches = 0;
		foreach ((Type model, string legacyEntry) in Registered)
		{
			string actual;
			try
			{
				actual = ModelDb.GetEntry(model);
			}
			catch (Exception ex)
			{
				mismatches++;
				Guardrails.Logger.Error($"ID 自检：读取 {model.Name} 的 ID 失败：{ex.Message}");
				continue;
			}
			if (!string.Equals(actual, legacyEntry, StringComparison.Ordinal))
			{
				mismatches++;
				Guardrails.Logger.Error($"ID 自检失败：{model.Name} 应为 {legacyEntry}，实际为 {actual}。旧存档与联机将不兼容！");
			}
		}
		if (mismatches == 0)
			Guardrails.Logger.Info($"ID 自检通过：{Registered.Count} 个模型的 ID 与旧版一致");
		return mismatches;
	}
}
