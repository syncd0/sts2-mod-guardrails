using System;
using System.Collections.Generic;
using MegaCrit.Sts2.Core.Runs;
using STS2RitsuLib.Patching.Models;

namespace Sts2Guardrails;

/// <summary>
/// 局内静态状态的唯一清理入口。
///
/// 规则：任何只在一局游戏内有意义的静态字段（等待中的任务、本局标记、计数器等），
/// 都要用 <see cref="Register"/> 登记清理动作，最好写在声明它的类型的静态构造函数里，
/// 和字段放在同一个文件（guardrails.py 的 static-state 规则按文件检查）。
///
/// 每次对局初始化（新开局和读档都会经过 <c>RunManager.InitializeShared</c>）开始时统一清理，
/// 无论上一局是胜利、失败、放弃、断线，还是中途保存退出，状态都带不进下一局。
///
/// 为什么不用 RitsuLib 的 RunStartedEvent / RunLoadedEvent：它们在对局初始化之后才发出，
/// 而读档恢复的局内状态、联机消息处理器等就是在初始化过程中建立的，事后清理会把刚建好的状态一起清掉。
///
/// 清理动作的写法：把字段恢复成声明时的初始值；等待中的 TaskCompletionSource 用 TrySetCanceled 结束，
/// 不要只把引用置空，否则还在等它的代码永远不会继续。
/// 不属于这里的东西：全局缓存（贴图、反射结果）、配置、联机消息处理器的注册与注销。
/// </summary>
internal static class RunScope
{
	private static readonly List<(string Owner, Action Reset)> Resets = new();

	/// <summary>runState 是否仍是正在进行的这一局。await 之后用它判断对局是否已被替换（回到主菜单、读档、重连）。</summary>
	public static bool IsCurrent(IRunState? runState)
		=> runState != null && ReferenceEquals(RunManager.Instance?.DebugOnlyGetState(), runState);

	/// <summary>登记一个局内状态清理动作。owner 用于日志定位，写声明状态的类名即可。</summary>
	public static void Register(string owner, Action reset)
	{
		lock (Resets)
		{
			Resets.Add((owner, reset));
		}
	}

	/// <summary>执行全部清理。单个清理失败只记日志，不影响其余清理。</summary>
	public static void ResetAll(string reason)
	{
		(string Owner, Action Reset)[] snapshot;
		lock (Resets)
		{
			snapshot = Resets.ToArray();
		}
		int failed = 0;
		foreach ((string owner, Action reset) in snapshot)
		{
			try
			{
				reset();
			}
			catch (Exception ex)
			{
				failed++;
				Guardrails.Logger.Error($"局内状态清理失败（{owner}）：{ex}");
			}
		}
		Guardrails.Logger.Info($"局内状态已清理（{reason}）：{snapshot.Length} 项，失败 {failed} 项");
	}
}

/// <summary>在 RunManager.InitializeShared 开头清理上一局的静态状态。由 <see cref="Features.InstallAll"/> 自动安装。</summary>
internal sealed class RunScopeResetPatch : IPatchMethod
{
	public static string PatchId => "guardrails_run_scope_reset";

	public static string Description => "对局初始化前清理上一局的静态状态";

	public static ModPatchTarget[] GetTargets() => new[]
	{
		PatchTarget.Method<RunManager>("InitializeShared"),
	};

	public static void Prefix()
	{
		RunScope.ResetAll("对局初始化");
	}
}
