// 游戏和 RitsuLib 的替身：只有 src/Guardrails 和示例用到的成员。
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;

namespace MegaCrit.Sts2.Core.Logging
{
	public enum LogType { Generic }

	public sealed class Logger(string name, LogType type)
	{
		public static readonly List<string> Lines = new();
		public string Name => name + type;
		public void Debug(string s) => Lines.Add("DEBUG " + s);
		public void Info(string s) => Lines.Add("INFO " + s);
		public void Warn(string s) => Lines.Add("WARN " + s);
		public void Error(string s) => Lines.Add("ERROR " + s);
	}
}

namespace MegaCrit.Sts2.Core.Modding
{
	public sealed class ModInitializerAttribute(string method) : Attribute { public string Method => method; }
}

namespace MegaCrit.Sts2.Core.Runs
{
	public interface IRunState { }

	public sealed class RunState : IRunState { }

	public sealed class RunManager
	{
		public static RunManager? Instance { get; set; } = new();
		public RunState? State;
		public RunState? DebugOnlyGetState() => State;
	}
}

namespace MegaCrit.Sts2.Core.Rooms
{
	public sealed class CombatRoom { }
}

namespace MegaCrit.Sts2.Core.Saves.Runs
{
	public enum SerializationCondition { SaveIfNotTypeDefault }

	public sealed class SavedPropertyAttribute(SerializationCondition condition) : Attribute { public SerializationCondition Condition => condition; }
}

namespace MegaCrit.Sts2.Core.Entities.Relics
{
	public enum RelicRarity { Common }
}

namespace MegaCrit.Sts2.Core.Entities.Players
{
	public sealed class Player
	{
		public Runs.IRunState RunState = new Runs.RunState();
		public List<Models.RelicModel> Relics = new();
	}
}

namespace MegaCrit.Sts2.Core.Models
{
	public abstract class RelicModel
	{
		public abstract Entities.Relics.RelicRarity Rarity { get; }
		public Entities.Players.Player? Owner { get; set; }
		public bool IsMelted => false;
		protected virtual bool IsAllowedInternal(Runs.IRunState runState) => true;
		public bool IsAllowed(Runs.IRunState runState) => IsAllowedInternal(runState);
		protected virtual void DeepCloneFields() { }
		protected void AssertMutable() { }
		public virtual Task BeforeCombatStart() => Task.CompletedTask;
		public virtual Task AfterCombatEnd(Rooms.CombatRoom room) => Task.CompletedTask;
	}

	public static class ModelDb
	{
		public static Func<Type, string> Entry = t => t.Name.ToUpperInvariant();
		public static string GetEntry(Type t) => Entry(t);
	}
}

namespace MegaCrit.Sts2.Core.Models.RelicPools
{
	public sealed class SharedRelicPool { }
}

namespace STS2RitsuLib.Content
{
	public readonly struct ModelPublicEntryOptions
	{
		public static ModelPublicEntryOptions FromFullPublicEntry(string _) => default;
	}

	public sealed class ModContentRegistry
	{
		public static Func<Type, bool> Accepts = _ => true;

		public void RegisterRelic(Type pool, Type relic, ModelPublicEntryOptions o)
		{
			if (!Accepts(relic))
				throw new InvalidOperationException("注册失败（注入）");
		}

		public void RegisterCard(Type pool, Type card, ModelPublicEntryOptions o) => RegisterRelic(pool, card, o);
	}
}

namespace STS2RitsuLib
{
	public static class RitsuLibFramework
	{
		public static readonly List<Patching.Core.ModPatcher> Patchers = new();
		public static Content.ModContentRegistry GetContentRegistry(string _) => new();

		public static Patching.Core.ModPatcher CreatePatcher(string mod, string name)
		{
			Patching.Core.ModPatcher p = new();
			Patchers.Add(p);
			return p;
		}
	}
}

namespace STS2RitsuLib.Patching.Models
{
	/// <summary>替身目标：Missing 找不到方法，Broken 安装时抛异常。</summary>
	public sealed record ModPatchTarget(string MethodName, bool IgnoreIfMissing = false, bool Missing = false, bool Broken = false);

	public static class PatchTarget
	{
		public static ModPatchTarget Method<T>(string name) => new(typeof(T).Name + "." + name);
	}

	public sealed record ModPatchInfo(string Id, bool IsCritical, ModPatchTarget Target);

	public interface IPatchMethod
	{
		static abstract string PatchId { get; }
		static virtual bool IsCritical => true;
		static virtual string Description => "Patch";
		static abstract ModPatchTarget[] GetTargets();
	}

	public sealed record DynamicPatchInfo(string Id, MethodBase OriginalMethod, bool IsCritical, bool Broken);
}

namespace STS2RitsuLib.Patching.Builders
{
	using Models;

	public sealed class DynamicPatchBuilder(string prefix)
	{
		private readonly List<DynamicPatchInfo> _patches = new();
		public IReadOnlyList<DynamicPatchInfo> Patches => _patches;

		public void Add(string id, bool critical = true, bool broken = false)
			=> _patches.Add(new(prefix + id, typeof(object).GetMethod("ToString")!, critical, broken));
	}
}

namespace STS2RitsuLib.Patching.Core
{
	using Models;

	/// <summary>
	/// 返回值规则照抄 RitsuLib 0.6.18 的 ModPatcher：只有关键补丁失败才返回 false 并回滚；
	/// 没有目标、可选补丁失败、IgnoreIfTargetMissing 的目标找不到，都返回 true。
	/// </summary>
	public sealed class ModPatcher
	{
		private readonly List<ModPatchInfo> _patches = new();
		private readonly List<DynamicPatchInfo> _dynamic = new();
		private readonly HashSet<string> _applied = new();

		public int RegisteredPatchCount => _patches.Count;
		public int AppliedPatchCount => _applied.Count;

		public void RegisterPatch<T>() where T : IPatchMethod
		{
			int n = 0;
			foreach (ModPatchTarget t in T.GetTargets())
				_patches.Add(new($"{T.PatchId}_{n++}", T.IsCritical, t));
		}

		public bool PatchAll()
		{
			bool ok = true;
			foreach (ModPatchInfo p in _patches)
			{
				if (!p.Target.Missing && !p.Target.Broken)
					_applied.Add(p.Id);
				else if (p.IsCritical && !(p.Target.Missing && p.Target.IgnoreIfMissing))
					ok = false;
			}
			if (!ok)
				UnpatchAll();
			return ok;
		}

		public bool ApplyDynamicPatches(IEnumerable<DynamicPatchInfo> patches, bool rollbackOnCriticalFailure = false)
		{
			bool ok = true;
			foreach (DynamicPatchInfo p in patches)
			{
				if (_dynamic.Any(x => x.Id == p.Id))
					continue;
				_dynamic.Add(p);
				if (!p.Broken)
					_applied.Add(p.Id);
				else if (p.IsCritical)
					ok = false;
			}
			if (!ok && rollbackOnCriticalFailure)
				UnpatchAll();
			return ok;
		}

		public void UnpatchAll() => _applied.Clear();
	}
}
