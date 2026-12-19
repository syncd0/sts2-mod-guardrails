namespace Ember.Relics;

[Pool(typeof(SharedRelicPool))]
public abstract class EmberRelic : CustomRelicModel { }

public sealed class Coal : EmberRelic
{
	private static readonly SavedSpireField<Player, int> Heat = new(() => 0, "Ember_Heat");
	private readonly SavedSpireField<Player, int> Smoke = new(() => 0, "Ember_Smoke"); // baselib-saved-field (not static)
	private static readonly SavedSpireField<Player, int> HeatAgain = new(() => 0, "Ember_Heat"); // baselib-saved-field (duplicate)
}

public sealed class Ash : CustomRelicModel { } // baselib-pool-missing

[CustomID("OLD_SPARK")]
public sealed class Spark : EmberRelic { }

public sealed class Cinder : EmberRelic { }
