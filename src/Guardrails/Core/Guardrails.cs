using System;
using MegaCrit.Sts2.Core.Logging;

namespace Sts2Guardrails;

/// <summary>
/// 本目录的入口。在模组初始化方法的第一行调用 <see cref="Init"/>。
///
/// 目录结构：
/// - Core/：不依赖任何框架，总是需要；
/// - RitsuLib/：用 RitsuLib 打补丁、注册内容的模组复制这个；
/// - Harmony/：用 BaseLib 或直接用 Harmony 的模组复制这个。
/// 两个适配目录可以同时复制，互不冲突。
///
/// 为什么是源码而不是 DLL：几个模组各带一份同名 DLL 时，游戏进程只会加载其中一个版本，
/// 版本不同就会出错。这里所有类型都是 internal，复制进你的工程后编译进你自己的程序集，互不影响。
/// 可以把命名空间改成你自己的，规则检查不依赖命名空间。
/// </summary>
internal static class Guardrails
{
	private static string? _modId; // guardrails:global 启动时设置一次

	private static Logger? _logger; // guardrails:global 启动时设置一次

	public static string ModId => _modId ?? throw NotInitialized();

	/// <summary>游戏自带的日志器，名字就是模组 Id。RitsuLib 和 BaseLib 的模组都能用。</summary>
	public static Logger Logger => _logger ?? throw NotInitialized();

	public static void Init(string modId)
	{
		if (string.IsNullOrWhiteSpace(modId))
			throw new ArgumentException("modId 不能为空", nameof(modId));
		_modId = modId;
		_logger = new Logger(modId, LogType.Generic);
		// 每次编译出的内容不同，这个标识就不同。sts2_preflight.py 拿它和编译产物比对，确认游戏里跑的是哪一版。
		var assembly = typeof(Guardrails).Assembly;
		_logger.Info($"[guardrails-build] {assembly.GetName().Name} {assembly.ManifestModule.ModuleVersionId}");
		Observation.Start();
	}

	private static InvalidOperationException NotInitialized()
		=> new("请先在模组初始化方法里调用 Guardrails.Init(modId)");
}

/// <summary>Optional, local-only diagnostic events. No game objects, log listener or network access.</summary>
internal static class Observation
{
	private static readonly object Gate = new();
	private static string? _session; // guardrails:global one session per mod initialization
	private static int _sequence; // guardrails:global ordering within a diagnostic session

	internal static void Start()
	{
		lock (Gate)
		{
			_session = null;
			_sequence = 0;
			if (Environment.GetEnvironmentVariable("STS2_GUARDRAILS_OBSERVE") != "1")
				return;
			_session = Guid.NewGuid().ToString("N");
			Emit("start", typeof(Guardrails).Assembly.GetName().Name ?? "");
		}
	}

	internal static void Emit(string kind, string name = "", bool ok = true, int count = 0)
	{
		if (_session == null) return;
		lock (Gate)
		{
			try
			{
				var data = new
				{
					v = 1, mod = Guardrails.ModId, session = _session, seq = ++_sequence,
					build = typeof(Guardrails).Assembly.ManifestModule.ModuleVersionId,
					kind, name, ok, count,
				};
				Guardrails.Logger.Info("[guardrails-event] " + System.Text.Json.JsonSerializer.Serialize(data));
			}
			catch (Exception)
			{
				// Optional diagnostics must never change patch installation or run reset behavior.
				_session = null;
			}
		}
	}
}
