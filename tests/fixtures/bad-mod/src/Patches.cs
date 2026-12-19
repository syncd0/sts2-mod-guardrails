using System.Threading.Tasks;
namespace Demo.Patches;

internal sealed class RegisteredPatch : IPatchMethod
{
	public static async void Postfix() { await Task.Yield(); } // async-void-hook
}

internal sealed class ForgottenPatch : IPatchMethod   // patch-unregistered + patch-undocumented
{
	public static void Prefix() { }
}

[HarmonyPatch(typeof(object), "ToString")]  // legacy-harmony
internal static class OldStylePatch { }
