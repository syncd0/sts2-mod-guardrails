using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using MegaCrit.Sts2.Core.Entities.Relics;
using MegaCrit.Sts2.Core.Modding;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Models.RelicPools;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;
using MegaCrit.Sts2.Core.Saves.Runs;
using STS2RitsuLib.Patching.Models;
using Sts2Guardrails;

namespace GuardrailsSample;

/// <summary>
/// 模组入口。每一步单独 try/catch：一步失败不连累后面的步骤。
/// 顺序：日志 → 补丁（按功能表安装）→ 内容注册 → ID 自检。
/// </summary>
[ModInitializer("Init")]
public static class Entry
{
	public static void Init()
	{
		Guardrails.Init("GuardrailsSample");
		Step("补丁安装", () => Features.InstallAll(FeatureTable.All()));
		// 补丁没装好也照样注册：不注册的话，旧存档里的这些遗物会读不出来。它们不会进掉落池，由 SampleRelic.IsAllowedInternal 拦下。
		Step("内容注册", () => LegacyIdRegistration.RegisterRelics(typeof(SharedRelicPool), new[] { typeof(Lantern) }));
		Step("ID 自检", () =>
		{
			int problems = LegacyIdRegistration.Verify();
			if (problems > 0)
				throw new InvalidOperationException($"{problems} 个模型没有注册上或 ID 变了。不要用这个版本继续旧存档或联机。");
		});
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

/// <summary>功能 Id 集中放在一处，代码里用 Features.IsEnabled(FeatureIds.Xxx) 查询。</summary>
internal static class FeatureIds
{
	public const string Lantern = "lantern";
}

/// <summary>
/// 功能表：每个补丁类都必须出现在这里（guardrails.py 的 patch-unregistered 规则会检查）。
/// 模块多了以后可以拆成 partial 文件，每个模块一个，便于并行修改。
/// </summary>
internal static class FeatureTable
{
	public static IEnumerable<Feature> All()
	{
		yield return GuardrailsRitsuLib.RunScopeFeature();
		yield return new Feature(FeatureIds.Lantern, "提灯",
			relics: new[] { typeof(Lantern) },
			required: new[] { HookSpec.Of<LanternGoldPatch>() });
	}
}

/// <summary>遗物基类：在掉落池判定里排除所属功能已停用的遗物。</summary>
public abstract class SampleRelic : RelicModel
{
	protected override bool IsAllowedInternal(IRunState runState) => Features.IsRelicActive(GetType());
}

/// <summary>
/// 演示：存档字段、每个实例自己的重入锁（克隆时重建）、战斗边界自愈、局内静态状态登记。
/// </summary>
public sealed class Lantern : SampleRelic
{
	// 局内静态状态：在静态构造函数里登记清理，和字段放在同一个文件。
	private static int _litThisRun;

	static Lantern() => RunScope.Register(nameof(Lantern), () => _litThisRun = 0);

	private int _charges;

	private HookLatch? _latch;

	private HookLatch Latch => _latch ??= new HookLatch(nameof(Lantern));

	public override RelicRarity Rarity => RelicRarity.Common;

	/// <summary>发布后不要改名或删除（guardrails.py 的 id-manifest 规则会检查）。</summary>
	[SavedProperty(SerializationCondition.SaveIfNotTypeDefault)]
	public int Charges
	{
		get => _charges;
		set
		{
			AssertMutable();
			_charges = value;
		}
	}

	internal static int LitThisRun => _litThisRun;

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
			IRunState? run = Owner?.RunState;
			await Task.Yield();
			// 等待期间对局可能已经被替换（回主菜单、读档、重连），这时不能再写状态。
			if (!RunScope.IsCurrent(run))
				return;
			Charges++;
			_litThisRun++;
		}
	}
}

/// <summary>
/// 补丁范例。理由要写进补丁登记表：为什么原生钩子和 RitsuLib 都做不到。
/// 这里只是演示写法，目标方法是随手选的公开方法。
/// </summary>
internal sealed class LanternGoldPatch : IPatchMethod
{
	public static string PatchId => "lantern_gold";

	public static string Description => "演示：在对局初始化后记录一行日志";

	public static ModPatchTarget[] GetTargets() => new[]
	{
		PatchTarget.Method<RunManager>("InitializeShared"),
	};

	public static void Postfix()
	{
		if (!Features.IsEnabled(FeatureIds.Lantern))
			return;
		Guardrails.Logger.Info($"提灯：新对局开始，本局点亮次数为 {Lantern.LitThisRun}");
	}
}
