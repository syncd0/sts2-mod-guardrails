"""Integration tests against the pinned reference assemblies, after building tools/api."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

DLL = Path(__file__).resolve().parents[1] / "tools/api/bin/Release/net9.0/Guardrails.Api.dll"


class ApiQueries(unittest.TestCase):
    def query(self, *args, status="ok", code=0, **overrides):
        proc = subprocess.run(["dotnet", str(DLL), *args], capture_output=True,
                              env={**os.environ, **overrides}, timeout=30)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        data = json.loads(proc.stdout)
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["status"], status)
        return data["result"]

    def test_agent_source_scope(self):
        root = Path(__file__).resolve().parents[1]
        for config, expected in [('guardrails.json', 'RitsuLibHooks.cs'),
                                 ('sample-baselib/guardrails.json', 'HarmonyHooks.cs')]:
            proc = subprocess.run([sys.executable, '-I', 'tools/agent.py', 'impact', 'RunScope',
                                   'ResetAll', '--config', config], cwd=root, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            analysis = json.loads(proc.stdout)['result']['analysis']
            self.assertEqual(analysis['total'], 1)
            self.assertEqual(Path(analysis['references'][0]['location']['path']).name, expected)

    def test_game_only(self):
        result = self.query("game", "search", "relicmodel", BASELIB_DIR="", RITSULIB_DIR="")
        self.assertIn({"name": "MegaCrit.Sts2.Core.Models.RelicModel", "assembly": "sts2"},
                      result["candidates"])
        self.query("game", "describe", "CustomRelicModel", status="not_found", code=1)

    def test_baselib(self):
        result = self.query("baselib", "describe", "BaseLib.Abstracts.CustomRelicModel")
        self.assertEqual(result["baseType"], "MegaCrit.Sts2.Core.Models.RelicModel")
        self.assertIn("public CustomRelicModel(bool autoAdd = true)",
                      [m["signature"] for m in result["members"]])

    def test_inherited_hooks(self):
        result = self.query("baselib", "overrides", "CustomRelicModel", "AfterCombat")
        self.assertTrue(any(m["owner"].endswith(".AbstractModel") and
                            "AfterCombatEnd(MegaCrit.Sts2.Core.Rooms.CombatRoom room)" in m["signature"]
                            for m in result["members"]))
        self.assertEqual(self.query("baselib", "overrides", "CustomRelicModel", ".ctor")["total"], 0)

    def test_ritsu_overloads(self):
        result = self.query("ritsulib", "describe", "ModContentRegistry", "RegisterRelic")
        self.assertEqual(result["assembly"], "STS2-RitsuLib.Runtime")
        signatures = {m["signature"] for m in result["members"]}
        self.assertEqual(len(signatures), 4)
        self.assertIn("public void RegisterRelic(System.Type poolType, System.Type relicType)", signatures)
        self.assertTrue(any("RegisterRelic<TPool, TRelic>()" in s and
                            "where TPool : MegaCrit.Sts2.Core.Models.RelicPoolModel" in s and
                            "where TRelic : MegaCrit.Sts2.Core.Models.RelicModel" in s for s in signatures))

    def test_impact_tracks_the_bound_game_symbol_and_override(self):
        with TemporaryDirectory() as root:
            main = Path(root) / "main.cs"
            linked = Path(root) / "linked source.cs"
            main.write_text(
                "using MegaCrit.Sts2.Core.Models;\n"
                "using MegaCrit.Sts2.Core.Rooms;\n"
                "abstract class Probe : AbstractModel {\n"
                "    public override System.Threading.Tasks.Task AfterCombatEnd(CombatRoom room)\n"
                "        => base.AfterCombatEnd(room);\n"
                "    void Local(Other other, CombatRoom room) => other.AfterCombatEnd(room);\n"
                "    string Ignored() => \"AfterCombatEnd\";\n"
                "}\n", encoding="utf-8")
            linked.write_text(
                "using MegaCrit.Sts2.Core.Models;\n"
                "using MegaCrit.Sts2.Core.Rooms;\n"
                "sealed class Other {\n"
                "    public void AfterCombatEnd(CombatRoom room) {}\n"
                "    public void Use(AbstractModel model, CombatRoom room) {\n"
                "#if ANALYZE\n"
                "#line 200 \"invented.cs\"\n"
                "        model.AfterCombatEnd(room);\n"
                "#endif\n"
                "    }\n"
                "}\n", encoding="utf-8")
            result = self.query("game", "impact", "AbstractModel", "AfterCombatEnd",
                                "--source", str(main), "--source", str(linked), "--define", "ANALYZE")
            self.assertEqual(result["errorTotal"], 0)
            self.assertEqual(result["symbol"]["assembly"], "sts2")
            self.assertEqual(result["total"], 3)
            self.assertEqual(
                [(r["kind"], Path(r["location"]["path"]).name, r["location"]["line"],
                  r["location"]["column"], r["location"]["endColumn"]) for r in result["references"]],
                [("reference", linked.name, 8, 15, 29), ("override", main.name, 4, 49, 63),
                 ("reference", main.name, 5, 17, 31)])

    def test_impact_selects_an_overload_on_a_source_defined_type(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "mod.cs"
            path.write_text(
                "namespace Mod;\n"
                "internal class Owner {\n"
                "    private static void Register(int item) {}\n"
                "    private static void Register(string item) {}\n"
                "    public static void Use() { Register(1); Register(\"two\"); }\n"
                "    public static string Name() => nameof(Register);\n"
                "}\n", encoding="utf-8")
            scope = ("--source", str(path))
            ambiguous = self.query("game", "impact", "Mod.Owner", "Register", *scope,
                                   status="ambiguous", code=1)
            self.assertEqual({c["documentationId"] for c in ambiguous["candidates"]},
                             {"M:Mod.Owner.Register(System.Int32)", "M:Mod.Owner.Register(System.String)"})
            result = self.query("game", "impact", "Query::Mod.Owner",
                                "M:Mod.Owner.Register(System.Int32)", *scope)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["references"][0]["location"]["line"], 5)
            self.assertEqual(result["references"][0]["location"]["column"], 32)
            self.assertEqual(result["candidateTotal"], 1)
            self.assertEqual(result["candidates"][0]["location"]["line"], 6)

    def test_impact_reports_incomplete_compilation_and_resolved_references(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "mod.cs"
            path.write_text(
                "using RelicAlias = MegaCrit.Sts2.Core.Models.RelicModel;\n"
                "class Probe { RelicAlias? relic; MissingType? missing; }\n",
                encoding="utf-8")
            result = self.query("game", "impact", "RelicModel", "--source", str(path),
                                status="incomplete_compilation", code=2)
            self.assertEqual(result["total"], 2)
            self.assertEqual([r["location"]["line"] for r in result["references"]], [1, 2])
            self.assertEqual(result["errorTotal"], 1)
            self.assertEqual(result["diagnostics"][0]["id"], "CS0246")
            self.assertEqual(result["diagnostics"][0]["location"]["line"], 2)
            self.query("game", "impact", "RelicModel", "--source", str(path.parent / "missing.cs"),
                       status="invalid_source", code=2)
            self.query("game", "impact", "RelicModel", status="usage", code=2)

    def test_impact_matches_what_a_real_project_compiles_against(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "mod.cs"
            path.write_text(
                "using MegaCrit.Sts2.Core.Models.Enchantments;\n"
                "class Probe {\n"
                "    STS2RitsuLib.Settings.ModSettingsText? text;\n"  # 在 RitsuLib 的附属程序集里
                "    Swift? swift;\n"                                  # 运行时实现程序集里有同名的内部命名空间
                "    List<int> list = new();\n"
                "}\n", encoding="utf-8")
            scope = ("impact", "Probe", "list", "--source", str(path))
            result = self.query("ritsulib", *scope, "--using", "System.Collections.Generic")
            self.assertEqual(result["errorTotal"], 0)
            result = self.query("ritsulib", *scope, status="incomplete_compilation", code=2)
            self.assertEqual([d["id"] for d in result["diagnostics"]], ["CS0246"])

    def test_impact_output_is_bounded_but_lists_every_file(self):
        with TemporaryDirectory() as root:
            args = []
            for name in ("a", "b"):
                path = Path(root) / f"{name}.cs"
                path.write_text(f"class {name}1 {{ void M() {{ " + "Owner.Run(); " * 80 + "} }\n", encoding="utf-8")
                args += ["--source", str(path)]
            path = Path(root) / "o.cs"
            path.write_text("class Owner { public static void Run() { } }\n", encoding="utf-8")
            result = self.query("game", "impact", "Owner", "Run", *args, "--source", str(path))
            self.assertEqual((result["total"], len(result["references"])), (160, 100))
            self.assertEqual([(Path(f["path"]).name, f["count"]) for f in result["files"]], [("a.cs", 80), ("b.cs", 80)])

    def test_impact_uses_the_framework_with_the_sample_linked_sources(self):
        root = DLL.parents[5]
        files = [root / "sample-baselib/SampleBaseLibMod.cs",
                 *sorted((root / "src/Guardrails/Core").glob("*.cs")),
                 *sorted((root / "src/Guardrails/Harmony").glob("*.cs"))]
        result = self.query("baselib", "impact", "BaseLib.Abstracts.CustomRelicModel",
                            *(arg for path in files for arg in ("--source", str(path))))
        self.assertEqual(result["symbol"]["assembly"], "BaseLib")
        self.assertTrue(any(r["location"]["path"] == str(files[0]) for r in result["references"]))

    def test_errors(self):
        self.query("baselib", "describe", "CustomRelicModel", BASELIB_DIR="", status="invalid_reference", code=2)
        self.query("game", "search", "", status="usage", code=2)
        self.query("game", "describe", "NoSuchSts2Class", status="not_found", code=1)


if __name__ == "__main__":
    unittest.main()
