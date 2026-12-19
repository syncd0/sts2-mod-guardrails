using System;
namespace Good;

public sealed class Lamp : RelicModel
{
	[SavedProperty] public int Fuel { get; set; }
	private static readonly object Gate = new();
	private static int _pending;
	static Lamp() => RunScope.Register(nameof(Lamp), () => _pending = 0);
	private static string _cache; // guardrails:global 贴图缓存，跨局复用
	public string Json = @"{ ""a"": 1 }";
	public char Q = '"';
	private static int Apply(string a, bool onlyMissing = false) => 1;
	public static System.Threading.Tasks.Task<int?> ShowAsync<T>(int a,
		System.Func<bool>? stillValid = null) => null;
	private static System.Reflection.FieldInfo? _field;
	private static bool _failureLogged;
}

internal sealed class LampPatch : IPatchMethod { public static void Postfix() { } }
