using System;
using System.Threading;

namespace Sts2Guardrails;

/// <summary>
/// 遗物钩子的重入锁，用来替代 <c>private bool _busy;</c> 这种裸布尔闸门。
///
/// 裸布尔的问题：钩子里 await 的任务如果永远不完成（战斗中途结束、对局被替换），
/// 布尔值就一直是 true，之后这个遗物再也不会触发，而且没有任何日志。
///
/// 这里多了三点，拦截语义不变（重入和重叠触发都返回 false）：
/// 1. 自愈：在下一场战斗开始时调用 <see cref="Reset"/> 强制释放，卡住时记警告；
/// 2. 世代令牌：Reset 之后，迟到的旧 Scope.Dispose 不会解开后来者的锁；
/// 3. 诊断：被拦截时记日志，并用 AsyncLocal 区分「同一调用链内的重入」与「重叠的独立触发」。
///
/// 用法：
/// <code>
/// if (!Latch.TryEnter(out var scope)) return;
/// using (scope) { await ...; }
/// </code>
/// 不要在同一个钩子里先 Reset 再 TryEnter：那等于每次都先开锁，重叠触发一个也拦不住。
/// 锁也不管「这一局还在不在」：await 之后要写状态的，先用 <see cref="RunScope.IsCurrent"/> 确认对局没被替换。
///
/// 克隆陷阱：遗物会被 MemberwiseClone，锁对象如果是普通字段，规范模型和克隆体会共用一把锁。
/// 写成惰性属性，并在 DeepCloneFields 里置空：
/// <code>
/// private HookLatch? _latch;
/// private HookLatch Latch => _latch ??= new HookLatch(nameof(MyRelic));
/// protected override void DeepCloneFields() { base.DeepCloneFields(); _latch = null; }
/// public override Task BeforeCombatStart() { Latch.Reset("战斗开始"); return Task.CompletedTask; }
/// </code>
/// </summary>
internal sealed class HookLatch
{
	/// <summary>持有期间的释放凭证。Dispose 幂等，且只释放自己那一次进入。</summary>
	public readonly struct Scope : IDisposable
	{
		private readonly HookLatch? _owner;

		private readonly long _token;

		internal Scope(HookLatch owner, long token)
		{
			_owner = owner;
			_token = token;
		}

		public void Dispose() => _owner?.Release(_token);
	}

	private readonly string _name;

	private readonly object _gate = new();

	// 当前持有者的令牌；0 表示未持有。
	private long _heldToken;

	private long _nextToken;

	private int _dropCount;

	// 当前异步流是哪次进入产生的。只用于日志区分，不参与放行判断。
	// 用可空的引用类型：值为 null 时 AsyncLocal 不在执行上下文里占位置。存 0 的话，锁用完后长寿命的上下文会一直留着它。
	private readonly AsyncLocal<object?> _flowToken = new();

	public HookLatch(string name)
	{
		_name = name;
	}

	public bool IsHeld
	{
		get
		{
			lock (_gate)
			{
				return _heldToken != 0;
			}
		}
	}

	public bool TryEnter(out Scope scope)
	{
		bool sameFlow;
		int drops;
		lock (_gate)
		{
			if (_heldToken == 0)
			{
				_heldToken = ++_nextToken;
				_dropCount = 0;
				_flowToken.Value = _heldToken;
				scope = new Scope(this, _heldToken);
				return true;
			}
			sameFlow = _flowToken.Value is long token && token == _heldToken;
			drops = ++_dropCount;
		}
		scope = default;
		// 只在第 1 次与之后每 10 次记录，避免刷屏。
		if (drops == 1 || drops % 10 == 0)
		{
			string kind = sameFlow ? "同一调用链内的重入（正常拦截）" : "重叠的独立触发（被丢弃）";
			Guardrails.Logger.Info($"{_name}：重入锁拦截{kind}，本次持有期间累计第 {drops} 次");
		}
		return false;
	}

	/// <summary>强制释放。在新的一轮开始时调用（战斗开始、进入房间），不要在要加锁的钩子里调用。当时仍被持有说明上次等待没有正常结束，记警告。</summary>
	public void Reset(string reason)
	{
		bool wasHeld;
		int drops;
		lock (_gate)
		{
			wasHeld = _heldToken != 0;
			drops = _dropCount;
			ForgetFlow(_heldToken);
			_heldToken = 0;
			_dropCount = 0;
		}
		if (wasHeld)
		{
			Guardrails.Logger.Warn($"{_name}：重入锁处于卡住状态，已强制释放（原因：{reason}；期间拦截 {drops} 次）");
		}
	}

	private void Release(long token)
	{
		ForgetFlow(token);
		lock (_gate)
		{
			if (_heldToken == token)
			{
				_heldToken = 0;
			}
		}
	}

	/// <summary>只能清掉当前异步流里的标记；别的流里的标记由那边的 Dispose 清。</summary>
	private void ForgetFlow(long token)
	{
		if (_flowToken.Value is long current && current == token)
			_flowToken.Value = null;
	}
}
