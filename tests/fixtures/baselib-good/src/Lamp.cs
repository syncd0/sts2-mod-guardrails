namespace Glow.Content.Relics;

[Pool(typeof(SharedRelicPool))] public abstract class GlowRelic : CustomRelicModel { }

public sealed class Lamp : GlowRelic
{
	private static readonly SavedSpireField<Player, int> Fuel = new(() => 0, "Glow_Fuel");
	private static int _pending;
	static Lamp() => RunScope.Register(nameof(Lamp), () => _pending = 0);
}

[HarmonyPatch(typeof(RunManager), "InitializeShared")]
[HarmonyPatchCategory(GuardrailsHarmony.Category)]
internal static class LampPatch { static void Postfix() { } }

internal static class Boot
{
	static void Init() { new Harmony("Glow").TryPatchAll(typeof(Boot).Assembly); }
}
