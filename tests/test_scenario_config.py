import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from tools.scenario_config import (
    configured_manifest, digest, identifier, load_config, prompts, storage_id,
)

ROOT = Path(__file__).resolve().parents[1] / "config"


class ScenarioConfigTests(unittest.TestCase):
    def test_afl_and_cricket_different_prompts_and_scene_counts(self):
        afl = load_config(ROOT, "afl", "grand-final-winning-kick")
        cricket = load_config(ROOT, "cricket", "ashes-winning-six")
        self.assertEqual(len(afl), 3)
        self.assertEqual(len(cricket), 4)
        self.assertIn("guernsey", prompts(afl["scene1"]["prompt_layers"])[0])
        self.assertIn("trousers", prompts(cricket["scene1"]["prompt_layers"])[0])
        self.assertNotIn("guernsey", prompts(cricket["scene1"]["prompt_layers"])[0])

    def test_prompt_order_and_version(self):
        scene = load_config(ROOT, "afl", "grand-final-winning-kick")["scene1"]
        layers = scene["prompt_layers"]
        layers["scene"]["generation"] = "Specific scene instruction"
        generation, validation = prompts(layers)
        self.assertTrue(generation.startswith(layers["global"]["generation"]))
        self.assertTrue(generation.endswith("Specific scene instruction"))
        self.assertIn(layers["sport"]["validation"], validation)
        before = digest(layers)
        layers["scene"]["version"] = "2"
        self.assertNotEqual(before, digest(layers))

    def manifest(self):
        config = load_config(ROOT, "afl", "grand-final-winning-kick")
        items = {scene: {"allowed_attempts": ["attempt-1"], "prompt_layers": item["prompt_layers"],
                        "prompt_sha256": digest(item["prompt_layers"])}
                 for scene, item in config.items()}
        return {"schema_version": 2, "scenario_id": "afl--grand-final-winning-kick",
                "sport": "afl", "scenario_name": "grand-final-winning-kick",
                "run_id": "a"*32, "items": {"north_melbourne": items}, "scene_order": list(items)}

    def check(self, manifest):
        return configured_manifest(manifest, "afl--grand-final-winning-kick", "a"*32, "north_melbourne")

    def test_manifest_order_and_team_identifiers(self):
        self.assertEqual(self.check(self.manifest()), ("afl", ["scene1", "scene2", "scene3"]))
        self.assertEqual(identifier("north_melbourne"), "north_melbourne")
        self.assertEqual(storage_id("cricket", "ashes-winning-six"), "cricket--ashes-winning-six")

    def test_manifest_rejects_changes(self):
        for mutate in (
            lambda x: x.update(sport="cricket"),
            lambda x: x["scene_order"].append("scene1"),
            lambda x: x["items"]["north_melbourne"]["scene1"].update(allowed_attempts=["attempt-1", "attempt-2"]),
            lambda x: x["items"]["north_melbourne"]["scene1"]["prompt_layers"]["scene"].update(generation="changed"),
            lambda x: x["items"].update(other={}),
        ):
            with self.subTest(mutate=mutate):
                manifest = copy.deepcopy(self.manifest())
                mutate(manifest)
                with self.assertRaises(ValueError):
                    self.check(manifest)

    def test_add_scenario_and_new_sport_without_code_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "config"
            shutil.copytree(ROOT, root)
            # Add a second AFL scenario using the existing AFL sport prompt.
            mark = {"sport": "afl", "scenario_id": "spectacular-mark", "version": "1",
                    "generation": "Preserve the airborne marking action.",
                    "validation": "Check the marking action.",
                    "scenes": [{"id": "opening", "filename": "opening.png"},
                               {"id": "catch", "filename": "catch.png", "prompt": {
                                   "version": "1", "generation": "Preserve both hands on the ball.",
                                   "validation": "Check hand placement."}}]}
            (root / "scenarios/afl/spectacular-mark.json").write_text(json.dumps(mark), encoding="utf-8")
            scenes = load_config(root, "afl", "spectacular-mark")
            self.assertEqual(list(scenes), ["opening", "catch"])
            generation, validation = prompts(scenes["catch"]["prompt_layers"])
            self.assertIn("guernsey", generation)
            self.assertIn("airborne marking", generation)
            self.assertIn("both hands", generation)
            self.assertIn("hand placement", validation)
            self.assertNotIn("winning-kick", generation)
            self.assertNotEqual(storage_id("afl", "spectacular-mark"),
                                storage_id("afl", "grand-final-winning-kick"))

            # Add an entirely new sport, with the same scenario and scene IDs.
            (root / "prompts/soccer.json").write_text(json.dumps({
                "version": "1", "generation": "Change only the target shirt and shorts.",
                "validation": "Check soccer kit."
            }), encoding="utf-8")
            (root / "scenarios/soccer").mkdir()
            soccer = dict(mark, sport="soccer", generation="Preserve the penalty kick.",
                          validation="Check penalty kick.")
            (root / "scenarios/soccer/spectacular-mark.json").write_text(json.dumps(soccer), encoding="utf-8")
            other = load_config(root, "soccer", "spectacular-mark")
            self.assertIn("soccer kit", prompts(other["opening"]["prompt_layers"])[1])
            self.assertNotIn("guernsey", prompts(other["opening"]["prompt_layers"])[0])
            self.assertNotEqual(storage_id("afl", "spectacular-mark"),
                                storage_id("soccer", "spectacular-mark"))

    def test_legacy_namespace_is_distinct(self):
        self.assertNotEqual(storage_id("afl", "pilot"), "pilot")
        self.assertNotEqual(storage_id("afl", "smoke-test"), "smoke-test")

    def test_path_traversal_rejected(self):
        for value in ("../afl", "afl/cricket", "afl--cricket", "UPPER", ""):
            with self.assertRaises(ValueError):
                identifier(value)


if __name__ == "__main__":
    unittest.main()
