using System;
namespace Demo.Relics;

public abstract class DemoRelic : RelicModel { }

public sealed class Lantern : DemoRelic
{
	[SavedProperty] public int Charges { get; set; }
	private static bool _paying;           // static-state
	private static System.Collections.Generic.Dictionary<Type, Type> _byBase = new(); // static-state
	// new Random() in a comment must not count
	private string Text = "new Random(1)";  // nor in a string

	public void Roll()
	{
		var r = new Random();               // nondeterministic-random
		var other = Owner.GetRelic<Lantern>(); // melted-relic-lookup
		try { Roll(); } catch (Exception) { }  // empty-catch
	}
}

public sealed class Mirror : DemoRelic
{
	[SavedProperty]
	public int Uses { get; set; }
	public void Ok()
	{
		var r = new Random(); // guardrails:allow nondeterministic-random 只用于本地动画
	}
}

namespace Demo.Relics.Moved;
public sealed class RenamedOldName : DemoRelic { }
