using System.Collections.Generic;
using System.Linq;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Models;

namespace Sts2Guardrails;

/// <summary>
/// 查询玩家持有的遗物时跳过已融化的副本。
///
/// 陷阱：<c>player.GetRelic&lt;T&gt;()</c> 返回第一个 T。玩家可能持有多个同类遗物（例如被蜡制效果复制过），
/// 前面那个已经融化（IsMelted）时，GetRelic 会返回它，后面仍然有效的副本就被漏掉了。
/// 在补丁或遗物回调里判断「玩家有没有某遗物」时，用这里的方法。
/// </summary>
internal static class RelicQueries
{
	/// <summary>第一个未融化的 T，没有则返回 null。</summary>
	public static T? ActiveRelic<T>(this Player? player) where T : RelicModel
		=> player?.Relics.OfType<T>().FirstOrDefault(r => !r.IsMelted);

	/// <summary>全部未融化的 T。</summary>
	public static IEnumerable<T> ActiveRelics<T>(this Player? player) where T : RelicModel
		=> player == null ? Enumerable.Empty<T>() : player.Relics.OfType<T>().Where(r => !r.IsMelted);
}
