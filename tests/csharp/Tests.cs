using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Threading;
using System.Threading.Tasks;
using GuardrailsSample;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Logging;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;
using STS2RitsuLib;
using STS2RitsuLib.Content;
using STS2RitsuLib.Patching.Models;
using Sts2Guardrails;

internal static class Tests
{
	private static int _failed;

	private static int Main(string[] args)
	{
		if (args is ["--observation-fixture"])
		{
			Environment.SetEnvironmentVariable("STS2_GUARDRAILS_OBSERVE", "1");
			ClearStatics();
			Enabled(HookSpec.Of<Good>());
			RunScope.ResetAll("fixture");
			foreach (string line in Logger.Lines) Console.WriteLine(line);
			return 0;
		}
		foreach (MethodInfo test in typeof(Tests).GetMethods(BindingFlags.NonPublic | BindingFlags.Static)
			.Where(m => m.GetCustomAttribute<TestAttribute>() != null))
		{
			ClearStatics();
			try
			{
				test.Invoke(null, null);
				Console.WriteLine($"ok    {test.Name}");
			}
			catch (TargetInvocationException ex)
			{
				_failed++;
				Console.WriteLine($"FAIL  {test.Name}：{ex.InnerException!.Message.Split('\n')[0]}");
			}
		}
		Console.WriteLine(_failed == 0 ? "全部通过" : $"{_failed} 个失败");
		return _failed == 0 ? 0 : 1;
	}

	/// <summary>真实进程里这些状态只初始化一次，测试之间要还原成刚启动的样子。</summary>
	private static void ClearStatics()
	{
		foreach (Type type in new[] { typeof(Features), typeof(PatchHost), typeof(LegacyIdRegistration) })
		{
			foreach (FieldInfo f in type.GetFields(BindingFlags.NonPublic | BindingFlags.Static).Where(f => !f.IsLiteral))
			{
				object? value = f.GetValue(null);
				if (value is IDictionary or IList)
					value.GetType().GetMethod("Clear")!.Invoke(value, null);
				else if (!f.IsInitOnly)
					f.SetValue(null, f.FieldType.IsValueType ? Activator.CreateInstance(f.FieldType) : null);
			}
		}
		Logger.Lines.Clear();
		RitsuLibFramework.Patchers.Clear();
		ModContentRegistry.Accepts = _ => true;
		ModelDb.Entry = t => t.Name.ToUpperInvariant();
		Guardrails.Init("Test");
	}

	private static void Equal<T>(T expected, T actual, string what)
	{
		if (!EqualityComparer<T>.Default.Equals(expected, actual))
			throw new Exception($"{what}：应为 {expected}，实际 {actual}");
	}

	private static void Logged(string text)
	{
		if (!Logger.Lines.Any(l => l.Contains(text)))
			throw new Exception($"日志里没有「{text}」：{string.Join(" | ", Logger.Lines)}");
	}

	private static Exception? Catch(Action action)
	{
		try
		{
			action();
			return null;
		}
		catch (Exception ex)
		{
			return ex;
		}
	}

	private static Feature Reset() => GuardrailsRitsuLib.RunScopeFeature();

	// ---------- 02：没有真正装上的补丁不能算成功 ----------

	private abstract class Patch
	{
		public static string PatchId => "p";
		public static void Postfix() { }
	}

	private sealed class Good : Patch, IPatchMethod { public static ModPatchTarget[] GetTargets() => [new("A"), new("B")]; }
	private sealed class NoTargets : Patch, IPatchMethod { public static ModPatchTarget[] GetTargets() => []; }
	private sealed class OptionalBroken : Patch, IPatchMethod
	{
		public static bool IsCritical => false;
		public static ModPatchTarget[] GetTargets() => [new("A"), new("B", Broken: true)];
	}
	private sealed class AllIgnored : Patch, IPatchMethod { public static ModPatchTarget[] GetTargets() => [new("Old", IgnoreIfMissing: true, Missing: true)]; }
	private sealed class OneOfTwoVersions : Patch, IPatchMethod { public static ModPatchTarget[] GetTargets() => [new("Old", IgnoreIfMissing: true, Missing: true), new("New", IgnoreIfMissing: true)]; }
	private sealed class CriticalMissing : Patch, IPatchMethod { public static ModPatchTarget[] GetTargets() => [new("A"), new("B", Missing: true)]; }

	private static bool Enabled(HookSpec hook)
	{
		Features.InstallAll(new[] { Reset(), new Feature("f", "功能", required: new[] { hook }) });
		return Features.IsEnabled("f");
	}

	private static int Applied => RitsuLibFramework.Patchers[^1].AppliedPatchCount;

	[Test] private static void Static_AllTargetsApplied() { Equal(true, Enabled(HookSpec.Of<Good>()), "启用"); Equal(2, Applied, "装上"); }
	[Test] private static void Static_NoTargets() { Equal(false, Enabled(HookSpec.Of<NoTargets>()), "启用"); Logged("NoTargets"); }
	[Test] private static void Static_NonCriticalFailure() { Equal(false, Enabled(HookSpec.Of<OptionalBroken>()), "启用"); Equal(0, Applied, "回滚后仍装着"); }
	[Test] private static void Static_AllIgnored() => Equal(false, Enabled(HookSpec.Of<AllIgnored>()), "启用");
	[Test] private static void Static_CriticalMissing() { Equal(false, Enabled(HookSpec.Of<CriticalMissing>()), "启用"); Equal(0, Applied, "回滚后仍装着"); }

	[Test] private static void Static_OneOfTwoVersionedTargets()
	{
		Equal(true, Enabled(HookSpec.Of<OneOfTwoVersions>()), "启用");
		Logged("IgnoreIfMissing");
	}

	[Test] private static void Dynamic_Results()
	{
		Equal(true, PatchHost.Install(HookSpec.Dynamic<Good>(b => { b.Add("1"); b.Add("2", critical: false); })), "全部装上");
		Equal(false, PatchHost.Install(HookSpec.Dynamic<NoTargets>(_ => { })), "没有目标");
		Equal(false, PatchHost.Install(HookSpec.Dynamic<OptionalBroken>(b => { b.Add("1"); b.Add("2", critical: false, broken: true); })), "可选目标失败");
		Equal(0, Applied, "回滚后仍装着");
		Equal(false, PatchHost.Install(HookSpec.Dynamic<AllIgnored>(b => { b.Add("1"); b.Add("1"); })), "重复的目标 Id");
	}

	// ---------- 03：同一类型的两个不同补丁不能共用结果 ----------

	[Test] private static void DifferentDynamicHooksWithOneOwner()
	{
		foreach (bool swap in new[] { false, true })
		{
			ClearStatics();
			Feature a = new("a", "甲", optional: new[] { HookSpec.Dynamic<Good>(b => b.Add("1")) });
			Feature c = new("b", "乙", required: new[] { HookSpec.Dynamic<Good>(b => b.Add("2", broken: true)) });
			Equal(typeof(InvalidOperationException), Catch(() => Features.InstallAll(swap ? [Reset(), c, a] : [Reset(), a, c]))?.GetType(), $"swap={swap}");
			Equal(false, Features.IsEnabled("b"), "失败后的功能");
		}
	}

	[Test] private static void StaticAndDynamicWithOneType()
		=> Equal(typeof(InvalidOperationException), Catch(() => Features.InstallAll([Reset(),
			new Feature("a", "甲", required: [HookSpec.Of<Good>()]), new Feature("b", "乙", required: [HookSpec.Dynamic<Good>(b => b.Add("1"))])]))?.GetType(), "异常");

	[Test] private static void SharedHooksAreInstalledOnce()
	{
		int runs = 0;
		HookSpec shared = HookSpec.Dynamic<CriticalMissing>(b => { runs++; b.Add("1"); });
		Features.InstallAll([Reset(), new Feature("a", "甲", required: [shared, HookSpec.Of<Good>()]), new Feature("b", "乙", required: [shared, HookSpec.Of<Good>()])]);
		Equal(1, runs, "安装次数");
		Equal(true, Features.IsEnabled("a") && Features.IsEnabled("b"), "启用");
		Equal(3, RitsuLibFramework.Patchers.Count, "补丁器");
	}

	// ---------- 04：安装没有成功时，依赖补丁的遗物不能进池 ----------

	[Test] private static void FailedInstallBlocksRelics()
	{
		Feature lantern = new("lantern", "提灯", relics: [typeof(Lantern)], required: [HookSpec.Of<Good>()]);
		IEnumerable<Feature> Throwing() { yield return Reset(); throw new Exception("功能表里的异常"); }
		foreach (IEnumerable<Feature> table in new[] { [lantern], [Reset(), lantern, lantern], Throwing() })
		{
			ClearStatics();
			Equal(false, Features.IsRelicActive(typeof(Lantern)), "安装前");
			Equal(true, Catch(() => Features.InstallAll(table)) != null, "抛异常");
			Equal(false, new Lantern().IsAllowed(new RunState()), "提灯可以进池");
			Equal(false, Features.IsEnabled("lantern"), "IsEnabled");
			Equal(1, Logger.Lines.Count(l => l.Contains("遗物都不会进入掉落池")), "提示次数");
			Equal(true, Catch(() => Features.InstallAll([Reset()])) != null, "失败后不能再装");
		}
	}

	[Test] private static void SuccessfulInstallAllowsRelics()
	{
		Features.InstallAll([Reset(), new Feature("l", "提灯", relics: [typeof(Lantern)], required: [HookSpec.Of<Good>()])]);
		Equal(true, Features.IsRelicActive(typeof(Lantern)), "提灯");
		Equal(true, Features.IsRelicActive(typeof(string)), "不属于任何功能");
		Equal(true, Catch(() => Features.InstallAll([Reset()])) != null, "第二次安装");
		Equal(true, Features.IsRelicActive(typeof(Lantern)), "第二次安装抛异常之后");
	}

	// ---------- 10：注册失败要算进自检结果 ----------

	[Test] private static void FailedRegistrationFailsVerify()
	{
		ModContentRegistry.Accepts = t => t != typeof(Lantern);
		LegacyIdRegistration.RegisterRelics(typeof(object), [typeof(Lantern), typeof(Good)]);
		Equal(1, LegacyIdRegistration.Verify(), "Verify");
		Equal(false, Logger.Lines.Any(l => l.Contains("自检通过")), "报告通过");
		Logged("Lantern");
	}

	[Test] private static void VerifyResults()
	{
		Equal(0, LegacyIdRegistration.Verify(), "没有登记过");
		Equal(false, Logger.Lines.Any(l => l.Contains("自检通过")), "没登记也报告通过");
		LegacyIdRegistration.RegisterRelics(typeof(object), [typeof(Lantern)]);
		Equal(0, LegacyIdRegistration.Verify(), "一致");
		Logged("ID 自检通过：1 个");
		ModelDb.Entry = _ => "CHANGED";
		Equal(1, LegacyIdRegistration.Verify(), "不一致");
	}

	[Test] private static void SampleReportsVerifyFailure()
	{
		ModContentRegistry.Accepts = _ => false;
		Entry.Init();
		Logged("初始化步骤「ID 自检」失败");
	}

	// ---------- 11：示例遗物 ----------

	/// <summary>把 await 之后的部分攒起来，由测试决定什么时候继续。</summary>
	private sealed class Pump : SynchronizationContext
	{
		private readonly Queue<Action> _queue = new();
		public override void Post(SendOrPostCallback d, object? state) => _queue.Enqueue(() => d(state));
		public void Run() { while (_queue.TryDequeue(out Action? a)) a(); }
	}

	private static void WithPump(Action<Pump, Lantern, RunState> body)
	{
		RunState run = new();
		RunManager.Instance!.State = run;
		SynchronizationContext? old = SynchronizationContext.Current;
		Pump pump = new();
		SynchronizationContext.SetSynchronizationContext(pump);
		try
		{
			RuntimeHelpers.RunClassConstructor(typeof(Lantern).TypeHandle);
			RunScope.ResetAll("测试");
			body(pump, new Lantern { Owner = new Player { RunState = run } }, run);
		}
		finally
		{
			SynchronizationContext.SetSynchronizationContext(old);
		}
	}

	[Test] private static void Sample_OverlappingTriggersCountOnce() => WithPump((pump, lantern, run) =>
	{
		Task a = lantern.AfterCombatEnd(new CombatRoom()), b = lantern.AfterCombatEnd(new CombatRoom());
		pump.Run();
		Equal(true, a.IsCompletedSuccessfully && b.IsCompletedSuccessfully, "完成");
		Equal(1, lantern.Charges, "Charges");
		_ = lantern.AfterCombatEnd(new CombatRoom());
		pump.Run();
		Equal(2, lantern.Charges, "下一场战斗");
	});

	[Test] private static void Sample_StaleTaskDoesNotTouchNextRun() => WithPump((pump, lantern, run) =>
	{
		_ = lantern.AfterCombatEnd(new CombatRoom());
		RunManager.Instance!.State = new RunState();
		RunScope.ResetAll("新对局");
		pump.Run();
		Equal(0, Lantern.LitThisRun, "下一局的计数");
		Equal(0, lantern.Charges, "旧遗物的计数");
	});

	[Test] private static void Sample_StuckLatchHealsAtCombatStart() => WithPump((pump, lantern, run) =>
	{
		_ = lantern.AfterCombatEnd(new CombatRoom()); // 一直没有继续
		lantern.BeforeCombatStart();
		Logged("强制释放");
		_ = lantern.AfterCombatEnd(new CombatRoom());
		pump.Run();
		Equal(true, lantern.Charges >= 1, "恢复后能触发");
	});

	// ---------- 22：锁释放后不在执行上下文里留东西 ----------

	[MethodImpl(MethodImplOptions.NoInlining)]
	private static List<WeakReference> UseLatches(bool reset)
	{
		FieldInfo flow = typeof(HookLatch).GetField("_flowToken", BindingFlags.NonPublic | BindingFlags.Instance)!;
		List<WeakReference> refs = new();
		for (int i = 0; i < 200; i++)
		{
			HookLatch latch = new("x");
			latch.TryEnter(out HookLatch.Scope scope);
			if (reset)
				latch.Reset("测试");
			scope.Dispose();
			refs.Add(new WeakReference(flow.GetValue(latch)));
		}
		return refs;
	}

	[Test] private static void ReleasedLatchesAreCollected()
	{
		foreach (bool reset in new[] { false, true })
		{
			List<WeakReference> refs = UseLatches(reset);
			for (int i = 0; i < 3; i++)
			{
				GC.Collect();
				GC.WaitForPendingFinalizers();
			}
			// 栈上可能还留着最后一个，所以不要求恰好为 0。
			Equal(true, refs.Count(r => r.IsAlive) <= 1, $"reset={reset}，仍存活 {refs.Count(r => r.IsAlive)} 个");
		}
	}

	[Test] private static void LatchStillTellsReentryFromOverlap()
	{
		HookLatch latch = new("x");
		using ManualResetEventSlim entered = new(), done = new();
		Task other;
		using (ExecutionContext.SuppressFlow())
			other = Task.Run(() => { entered.Wait(); latch.TryEnter(out _); done.Set(); });
		latch.TryEnter(out HookLatch.Scope scope);
		entered.Set();
		done.Wait();
		Logged("重叠的独立触发");
		latch.Reset("测试");
		scope.Dispose();
		latch.TryEnter(out HookLatch.Scope second);
		scope.Dispose(); // 迟到的旧凭证不能解开后来者
		Equal(true, latch.IsHeld, "仍持有");
		Equal(false, latch.TryEnter(out _), "重入");
		Logged("同一调用链内的重入");
		second.Dispose();
		Equal(false, latch.IsHeld, "释放");
	}

	[Test] private static void ObservationsAreOptInAndReportFailures()
	{
		const string key = "STS2_GUARDRAILS_OBSERVE";
		string? old = Environment.GetEnvironmentVariable(key);
		try
		{
			Environment.SetEnvironmentVariable(key, null);
			Logger.Lines.Clear();
			Guardrails.Init("Test");
			Equal(false, Logger.Lines.Any(l => l.Contains("[guardrails-event]")), "默认关闭");
			Environment.SetEnvironmentVariable(key, "1");
			Guardrails.Init("Test");
			Equal(false, Enabled(HookSpec.Of<NoTargets>()), "失败时功能停用");
			Logged("[guardrails-event]");
			Logged(@"""kind"":""feature"",""name"":""f"",""ok"":false");
		}
		finally { Environment.SetEnvironmentVariable(key, old); }
	}

	[Test] private static void InitLogsTheBuildId()
		=> Logged($"[guardrails-build] GuardrailsTests {typeof(Guardrails).Module.ModuleVersionId}");
}

[AttributeUsage(AttributeTargets.Method)]
internal sealed class TestAttribute : Attribute;
