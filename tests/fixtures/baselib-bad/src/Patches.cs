namespace Ember.Patches;

[HarmonyPatch(typeof(RunManager), "InitializeShared")]
[HarmonyPatchCategory(GuardrailsHarmony.Category)]
internal static class GatedPatch { static void Postfix() { } }

[HarmonyPatch(typeof(RunManager), "InitializeShared")]
[HarmonyPatchCategory(GuardrailsHarmony.Category)]
internal static class ForgottenGatedPatch { static void Postfix() { } } // patch-unregistered

[HarmonyPatch(typeof(RunManager), "CleanUp")]
internal static class OldPatch { static void Postfix() { } } // patch-ungated

[HarmonyPatch(typeof(RunManager), "Launch")]
internal static class RegisteredNoCategoryPatch { } // patch-double-install

internal static class Boot
{
	static void Init() { new Harmony("Ember").TryPatchAll(typeof(Boot).Assembly); }
}
