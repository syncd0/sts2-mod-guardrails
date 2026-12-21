using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using BaseLib.Abstracts;
using BaseLib.Extensions;
using BaseLib.Utils;
using HarmonyLib;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Entities.Relics;
using MegaCrit.Sts2.Core.Modding;
using MegaCrit.Sts2.Core.Models.RelicPools;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;
using Sts2Guardrails;

// BaseLib 的 ModelId 前缀取根命名空间的第一段：这里所有模型的 ID 都以 EMBERMOD- 开头。
// 发布之后不要改根命名空间和类名（guardrails.py 的 id-manifest 规则按 BaseLib 的规则检查）；
// 子命名空间（EmberMod.Relics → EmberMod.Content.Relics）可以随便移动。
namespace EmberMod.Relics;

/// <summary>
/// 模组入口。每一步单独 try/catch：一步失败不连累后面的步骤。
/// </summary>
[ModInitializer("Init")]
public static class Entry
{
	public const string ModId = "EmberMod";

	public static void Init()
	{
		Guardrails.Init(ModId);
		// 受功能表管理的补丁：带 GuardrailsHarmony.Category 分类，逐个安装，失败就停用所属功能。
		Step("补丁安装（功能表）", () => Features.InstallAll(FeatureTable.All()));
		// 还没迁移的旧补丁：继续用 BaseLib 的 TryPatchAll 批量安装。它跳过带分类的类，所以上面的补丁不会被装两次。
		// 不要用 Harmony 的 PatchAll：它不看分类。
		Step("补丁安装（旧补丁）", () => new Harmony(ModId).TryPatchAll(typeof(Entry).Assembly));
	}

	private static void Step(string name, Action action)
	{
		try
		{
			action();
		}
		catch (Exception ex)
		{
			Guardrails.Logger.Error($"初始化步骤「{name}」失败：{ex}");
		}
	}
}

internal static class FeatureIds
{
	public const string Ember = "ember";
}

/// <summary>功能表：每个带 GuardrailsHarmony.Category 的补丁类都必须登记在这里。</summary>
internal static class FeatureTable
{
	public static IEnumerable<Feature> All()
	{
		yield return GuardrailsHarmony.RunScopeFeature();
		yield return new Feature(FeatureIds.Ember, "余烬",
			relics: new[] { typeof(Ember) },
			required: new[] { HookSpec.Harmony(typeof(EmberRunStartPatch)) });
	}
}

/// <summary>
/// 遗物基类：BaseLib 的 CustomRelicModel 负责注册和 ID 前缀，这里再加一层「功能停用时不进掉落池」。
/// [Pool] 是 BaseLib 必需的（可继承）：没有它，BaseLib 在注册时抛异常。
/// </summary>
[Pool(typeof(SharedRelicPool))]
public abstract class EmberRelic : CustomRelicModel
{
	protected override bool IsAllowedInternal(IRunState runState) => Features.IsRelicActive(GetType());
}

/// <summary>
/// 演示：BaseLib 的存档字段、每实例重入锁、局内静态状态登记。
/// </summary>
public sealed class Ember : EmberRelic
{
	// BaseLib 的存档字段：必须是静态字段。存档里的键是「持有者类型短名_名字」，这里是 Player_EmberMod_Lit。
	// 键里没有模组 Id，所以名字里自己带上模组前缀，避免和别的模组撞名。
	// 发布之后不要改持有者类型和名字（guardrails.py 的 id-manifest 规则会记录它们）。
	private static readonly SavedSpireField<Player, int> LitCount = new(() => 0, "EmberMod_Lit");

	// 局内静态状态：在静态构造函数里登记清理，和字段放在同一个文件。
	private static int _flaresThisRun;

	static Ember() => RunScope.Register(nameof(Ember), () => _flaresThisRun = 0);

	private HookLatch? _latch;

	private HookLatch Latch => _latch ??= new HookLatch(nameof(Ember));

	public override RelicRarity Rarity => RelicRarity.Common;

	internal static int FlaresThisRun => _flaresThisRun;

	protected override void DeepCloneFields()
	{
		base.DeepCloneFields();
		_latch = null;
	}

	public override Task BeforeCombatStart()
	{
		Latch.Reset("战斗开始");
		return Task.CompletedTask;
	}

	public override async Task AfterCombatEnd(CombatRoom room)
	{
		// 这里不能先 Reset：卡住的锁由 BeforeCombatStart 释放。
		if (!Latch.TryEnter(out HookLatch.Scope scope))
			return;
		using (scope)
		{
			Player? owner = Owner;
			await Task.Yield();
			// 等待期间对局可能已经被替换（回主菜单、读档、重连），这时不能再写状态。
			if (owner == null || !RunScope.IsCurrent(owner.RunState))
				return;
			LitCount.Set(owner, LitCount.Get(owner) + 1);
			_flaresThisRun++;
		}
	}
}

/// <summary>受功能表管理的补丁：带分类，登记在 FeatureTable 里。理由写进补丁登记表。</summary>
[HarmonyPatch(typeof(RunManager), "InitializeShared")] // 非公开方法，不能用 nameof
[HarmonyPatchCategory(GuardrailsHarmony.Category)]
internal static class EmberRunStartPatch
{
	[HarmonyPostfix]
	private static void Postfix()
	{
		if (!Features.IsEnabled(FeatureIds.Ember))
			return;
		Guardrails.Logger.Info($"余烬：新对局开始，本局火花次数为 {Ember.FlaresThisRun}");
	}
}

/// <summary>
/// 还没迁移的旧补丁：不带分类，由 TryPatchAll 安装。装不上只记日志，不会停用任何功能。
/// guardrails.py 会以 patch-ungated 警告提醒它不受功能表管理。
/// </summary>
[HarmonyPatch(typeof(RunManager), "InitializeShared")] // 非公开方法，不能用 nameof
internal static class LegacyLogPatch // guardrails:allow patch-ungated 示例：演示迁移期间新旧补丁共存
{
	[HarmonyPostfix]
	private static void Postfix() => Guardrails.Logger.Debug("旧补丁仍由 TryPatchAll 安装");
}
