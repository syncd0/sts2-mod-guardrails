namespace Demo.Core;
internal static partial class FeatureTable
{
	static object[] All = { HookSpec.Of<RegisteredPatch>(), HookSpec.Of<GhostPatch>() }; // patch-dangling
}
