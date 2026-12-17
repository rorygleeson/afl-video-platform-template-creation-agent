"""Test the same Runtime/Lambda path offline with fake AWS and image adapters."""
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from tools.scenario_config import digest, load_config, storage_id
from tools.master_assets import PNG_SIGNATURE

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ConfiguredFlowTests(unittest.TestCase):
    def setUp(self):
        self.objects = {}
        self.edits = []
        self.gateway_calls = []
        self.run = "a" * 32
        self.team = "example_team"
        self.context = types.SimpleNamespace(aws_request_id="test-request")

        def edit(key, model, size, quality, original, refs, prompt):
            self.edits.append((original, refs, prompt))
            return b"fake output", {"width": 1024, "height": 1536}

        class Storage:
            def __init__(inner, client, bucket):
                pass
            def read_json(inner, key):
                return self.objects[key]
            def read(inner, key, version):
                return self.objects[key]
            def claim(inner, key, value):
                if key in self.objects:
                    return False
                self.objects[key] = value
                return True
            def optional_json(inner, key):
                return self.objects.get(key)
            def create(inner, key, value, content_type):
                self.objects[key] = value
                return {"VersionId": "test-version"}
            def create_json(inner, key, value):
                self.objects[key] = value

        class Gateway:
            def __init__(inner, url, region):
                pass
            def generate_team_image(inner, args):
                self.gateway_calls.append(args.copy())
                result = self.handler.handler(args, self.context)
                return {"isError": False, "content": [{"text": json.dumps(result)}]}

        class App:
            def entrypoint(inner, callback):
                return callback

        def client(name, **kwargs):
            if name == "sts":
                return types.SimpleNamespace(get_caller_identity=lambda: {"Account": "123456789012"})
            if name == "secretsmanager":
                return types.SimpleNamespace(get_secret_value=lambda **kwargs: {"SecretString": '{"OPENAI_API_KEY":"fake"}'})
            if name == "s3":
                def get_object(**kwargs):
                    return {"VersionId": "test-version", "Body": io.BytesIO(self.objects[kwargs["Key"]])}
                return types.SimpleNamespace(get_object=get_object)
            return object()

        modules = {
            "boto3": types.SimpleNamespace(client=client),
            "tools.s3_storage": types.SimpleNamespace(Storage=Storage),
            "tools.openai_editor": types.SimpleNamespace(edit=edit),
            "tools.gateway_client": types.SimpleNamespace(GatewayClient=Gateway),
            "agent.strands_agent": types.SimpleNamespace(probe=lambda: {}),
            "bedrock_agentcore": types.ModuleType("bedrock_agentcore"),
            "bedrock_agentcore.runtime": types.SimpleNamespace(BedrockAgentCoreApp=App),
        }
        self.addCleanup(patch.stopall)
        patch.dict(sys.modules, modules).start()
        patch.dict(os.environ, {
            "WORKSPACE_BUCKET": "fake", "WORKSPACE_REGION": "us-east-1",
            "GATEWAY_URL": "fake", "OPENAI_SECRET_ID": "fake",
            "IMAGE_MODEL": "fake", "IMAGE_SIZE": "1024x1536", "IMAGE_QUALITY": "medium"
        }).start()
        self.handler = load_module("test_image_handler", "lambda/image_editor/handler.py")
        self.runtime = load_module("test_agent_runtime", "agent/runtime.py")

    def setup_run(self, sport, scenario):
        self.scenario = storage_id(sport, scenario)
        config = load_config(ROOT / "config", sport, scenario)
        self.root = f"scenarios/{self.scenario}/runs/{self.run}"
        def pointer(key, data):
            self.objects[key] = data
            return {"key": key, "version_id": "test-version",
                    "sha256": hashlib.sha256(data).hexdigest()}
        kit = pointer(f"references/{sport}/{self.team}/kit.png", sport.encode())
        work = {}
        for scene, item in config.items():
            original = pointer(f"scenarios/{self.scenario}/input/master/{item['filename']}", scene.encode())
            work[scene] = {"original": original, "references": [kit], "allowed_attempts": ["attempt-1"],
                           "prompt_layers": item["prompt_layers"], "prompt_sha256": digest(item["prompt_layers"])}
        self.objects[self.root + "/manifest.json"] = {
            "schema_version": 2, "sport": sport, "scenario_name": scenario,
            "scenario_id": self.scenario, "run_id": self.run,
            "scene_order": list(config), "items": {self.team: work}}
        self.payload = {"operation": "generate_configured_set", "run_id": self.run,
                        "scenario_id": self.scenario, "team_id": self.team}
        return len(config)

    def test_runtime_to_lambda_uses_sport_specific_prompts_and_namespaces(self):
        for sport, scenario, term in (
            ("afl", "spectacular-mark", "guernsey"),
            ("cricket", "ashes-winning-six", "trousers"),
        ):
            with self.subTest(sport=sport):
                count = self.setup_run(sport, scenario)
                result = self.runtime.invoke(self.payload)
                self.assertEqual(result["status"], "SUCCESS")
                self.assertEqual(len(result["results"]), count)
                self.assertEqual(len(self.gateway_calls), count + 1)
                self.assertEqual(self.gateway_calls[0]["attempt_id"], "config-probe")
                self.assertEqual(len(self.edits), count)
                for _, refs, prompt in self.edits:
                    self.assertEqual(refs, [sport.encode()])
                    self.assertIn(term, prompt)
                if sport == "cricket":
                    self.assertNotIn("guernsey", self.edits[0][2])
                self.gateway_calls.clear()
                self.edits.clear()

    def test_runtime_checks_then_creates_manifest_from_s3_without_laptop_assets(self):
        config_root = ROOT / "config"
        for relative in ("prompts/global.json", "prompts/afl.json", "scenarios/afl/spectacular-mark.json"):
            self.objects["scenarios/_config/input/" + relative] = (config_root / relative).read_bytes()
        self.objects["references/afl/example_team/kit.png"] = PNG_SIGNATURE + b"kit"
        for scene in ("scene1", "scene2", "scene3"):
            self.objects[f"scenarios/afl--spectacular-mark/input/master/{scene}-start-masked.png"] = PNG_SIGNATURE + scene.encode()
        selection = {"sport": "afl", "scenario": "spectacular-mark", "team_id": self.team}
        before = set(self.objects)
        check = self.runtime.invoke(dict(selection, operation="check_configured_set"))
        self.assertEqual(check["status"], "CHECKED")
        self.assertEqual(set(self.objects), before)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])
        planned = self.runtime.invoke(dict(selection, operation="prepare_configured_set"))
        self.assertEqual(planned["status"], "READY")
        self.assertEqual(planned["max_paid_edits"], 3)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])
        run = planned["run_id"]
        scenario = planned["scenario_id"]
        manifest = self.objects[f"scenarios/{scenario}/runs/{run}/manifest.json"]
        self.assertEqual(manifest["prepared_by"], "agentcore-runtime")
        self.assertEqual(len(manifest["config_versions"]), 3)
        self.assertEqual(manifest["items"][self.team]["scene1"]["references"][0]["key"],
                         "references/afl/example_team/kit.png")
        result = self.runtime.invoke({"operation": "generate_configured_set", "scenario_id": scenario,
                                      "team_id": self.team, "run_id": run})
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(len(self.edits), 3)

    def test_runtime_missing_config_rejects_before_paid_calls(self):
        result = self.runtime.invoke({"operation": "prepare_configured_set", "sport": "afl",
                                      "scenario": "spectacular-mark", "team_id": self.team})
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(self.gateway_calls, [])
        self.assertEqual(self.edits, [])
        self.assertEqual(self.objects, {})

    def test_mismatched_sport_reference_fails_before_paid_edit(self):
        self.setup_run("cricket", "ashes-winning-six")
        manifest = self.objects[self.root + "/manifest.json"]
        ref = manifest["items"][self.team]["scene1"]["references"][0]
        ref["key"] = ref["key"].replace("references/cricket/", "references/afl/")
        result = self.runtime.invoke(self.payload)
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(result["results"]["scene1"]["status"], "FAILED")
        self.assertEqual(self.edits, [])

    def test_schema_less_manifest_cannot_use_configured_namespace(self):
        self.setup_run("cricket", "ashes-winning-six")
        self.objects[self.root + "/manifest.json"].pop("schema_version")
        result = self.runtime.invoke(self.payload)
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])


if __name__ == "__main__":
    unittest.main()
