"""Integration tests against the pinned reference assemblies, after building tools/api."""
import json
import os
from pathlib import Path
import subprocess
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

    def test_errors(self):
        self.query("baselib", "describe", "CustomRelicModel", BASELIB_DIR="", status="invalid_reference", code=2)
        self.query("game", "search", "", status="usage", code=2)
        self.query("game", "describe", "NoSuchSts2Class", status="not_found", code=1)


if __name__ == "__main__":
    unittest.main()
