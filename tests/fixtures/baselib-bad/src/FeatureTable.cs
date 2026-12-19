namespace Ember.Core;

internal static class FeatureTable
{
	static object[] All = { HookSpec.Harmony(typeof(GatedPatch)), HookSpec.Harmony(typeof(RegisteredNoCategoryPatch)) }; // guardrails:global 测试用
}
