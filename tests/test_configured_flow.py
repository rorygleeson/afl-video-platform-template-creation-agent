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
from PIL import Image
from functools import lru_cache

@lru_cache(maxsize=128)
def fake_png(data=b''):
    output = io.BytesIO()
    size = (1152, 2048) if data == b"output" else (1080, 1920)
    Image.new("RGB", size, tuple(hashlib.sha256(data).digest()[:3])).save(output, format="PNG")
    return output.getvalue()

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
        self.reviews = []
        self.timeline = []
        self.gateway_calls = []
        self.run = "a" * 32
        self.team = "example_team"
        self.context = types.SimpleNamespace(aws_request_id="test-request")

        def edit(key, model, size, quality, original, refs, prompt):
            self.edits.append((original, refs, prompt))
            self.timeline.append('generate')
            return fake_png(b"output"), {"width": 1152, "height": 2048}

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
            def add_async_task(inner, name):
                return "task"
            def complete_async_task(inner, task_id):
                pass

        def client(name, **kwargs):
            if name == "sts":
                return types.SimpleNamespace(get_caller_identity=lambda: {"Account": "123456789012"})
            if name == "secretsmanager":
                return types.SimpleNamespace(get_secret_value=lambda **kwargs: {"SecretString": '{"OPENAI_API_KEY":"fake"}'})
            if name == "s3":
                def get_object(**kwargs):
                    return {"VersionId": "test-version", "Body": io.BytesIO(self.objects[kwargs["Key"]])}
                def get_paginator(name):
                    def paginate(**kwargs):
                        return [{"Contents": [{"Key": key} for key in self.objects
                                             if key.startswith(kwargs["Prefix"])]}]
                    return types.SimpleNamespace(paginate=paginate)
                return types.SimpleNamespace(get_object=get_object, get_paginator=get_paginator)
            return object()

        modules = {
            "boto3": types.SimpleNamespace(client=client),
            "botocore": types.ModuleType("botocore"),
            "botocore.exceptions": types.SimpleNamespace(ClientError=type("ClientError", (Exception,), {})),
            "tools.s3_storage": types.SimpleNamespace(Storage=Storage),
            "tools.openai_editor": types.SimpleNamespace(edit=edit),
            "tools.gateway_client": types.SimpleNamespace(GatewayClient=Gateway),
            "agent.strands_agent": types.SimpleNamespace(probe=lambda: {}),
            "bedrock_agentcore": types.ModuleType("bedrock_agentcore"),
            "bedrock_agentcore.runtime": types.SimpleNamespace(BedrockAgentCoreApp=App),
        }
        self.addCleanup(patch.stopall)
        patch('builtins.print').start()
        patch.dict(sys.modules, modules).start()
        patch.dict(os.environ, {
            "WORKSPACE_BUCKET": "fake", "WORKSPACE_REGION": "us-east-1",
            "GATEWAY_URL": "fake", "OPENAI_SECRET_ID": "fake",
            "IMAGE_MODEL": "fake", "IMAGE_SIZE": "1152x2048", "IMAGE_QUALITY": "medium", "CLAUDE_MODEL_ID": "test-claude"
        }).start()
        self.handler = load_module("test_image_handler", "lambda/image_editor/handler.py")
        self.runtime = load_module("test_agent_runtime", "agent/runtime.py")
        def converse(**kwargs):
            self.reviews.append(kwargs)
            self.timeline.append('review')
            return {"stopReason": "end_turn",
                    "output": {"message": {"content": [{"text": '{"review":{"verdict":"PASS"}}'}]}},
                    "usage": {"inputTokens": 10, "outputTokens": 5}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)

    def test_candidate_normalization_dimensions(self):
        data = self.handler.normalize_candidate(fake_png(b"output"))
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, (1080, 1920))
            self.assertEqual(image.format, "PNG")

    def test_reject_non_portrait_ratio(self):
        output = io.BytesIO()
        Image.new("RGB", (1024, 1536)).save(output, format="PNG")
        with self.assertRaises(ValueError):
            self.handler.normalize_candidate(output.getvalue())

    def setup_run(self, sport, scenario):
        self.scenario = storage_id(sport, scenario)
        config = load_config(ROOT / "config", sport, scenario)
        self.root = f"scenarios/{self.scenario}/runs/{self.run}"
        def pointer(key, data):
            self.objects[key] = data
            return {"key": key, "version_id": "test-version",
                    "sha256": hashlib.sha256(data).hexdigest()}
        kit = pointer(f"references/{sport}/{self.team}/kit.png", fake_png(sport.encode()))
        work = {}
        for scene, item in config.items():
            original = pointer(f"scenarios/{self.scenario}/input/master/{item['filename']}", fake_png(scene.encode()))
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
                self.assertEqual(len(self.reviews), count)
                self.assertEqual(self.timeline, ['generate'] * count + ['review'] * count)
                self.timeline.clear()
                self.reviews.clear()
                for _, refs, prompt in self.edits:
                    self.assertEqual(refs, [fake_png(sport.encode())])
                    self.assertIn(term, prompt)
                if sport == "cricket":
                    self.assertNotIn("guernsey", self.edits[0][2])
                self.gateway_calls.clear()
                self.edits.clear()

    def test_runtime_checks_then_creates_manifest_from_s3_without_laptop_assets(self):
        config_root = ROOT / "config"
        for relative in ("prompts/global.json", "prompts/afl.json", "scenarios/afl/spectacular-mark.json"):
            self.objects["scenarios/_config/input/" + relative] = (config_root / relative).read_bytes()
        self.objects["references/afl/example_team/kit.png"] = fake_png(b"kit")
        for scene in ("scene1", "scene2", "scene3"):
            self.objects[f"scenarios/afl--spectacular-mark/input/master/{scene}-start-masked.png"] = fake_png(scene.encode())
        selection = {"sport": "afl", "scenario": "spectacular-mark", "team_id": self.team}
        before = set(self.objects)
        check = self.runtime.invoke(dict(selection, operation="check_configured_set"))
        self.assertEqual(check["status"], "CHECKED")
        self.assertEqual(set(self.objects), before)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])
        planned = self.runtime.invoke(dict(selection, operation="prepare_configured_set"))
        self.assertEqual(planned["status"], "READY")
        self.assertEqual(planned["max_paid_edits"], 9)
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

    def seed_batch(self):
        root = ROOT / "config"
        for relative in ("prompts/global.json", "prompts/afl.json", "scenarios/afl/spectacular-mark.json"):
            self.objects["scenarios/_config/input/" + relative] = (root / relative).read_bytes()
        for team in ("richmond", "carlton"):
            self.objects[f"references/afl/{team}/kit.png"] = fake_png(team.encode())
        self.objects["references/afl/old/pilot/kit.png"] = PNG_SIGNATURE
        for s in ("scene1", "scene2", "scene3"):
            self.objects[f"scenarios/afl--spectacular-mark/input/master/{s}-start-masked.png"] = fake_png(s.encode())
        return {"sport": "afl", "scenario": "spectacular-mark", "all_teams": True,
                "expected_teams": 2}

    def test_batch_discovery_prepare_and_single_start(self):
        selection = self.seed_batch()
        before = set(self.objects)
        check = self.runtime.invoke(dict(selection, operation="check_batch"))
        self.assertEqual(check["teams"], ["carlton", "richmond"])
        self.assertEqual(check["max_paid_edits"], 18)
        self.assertEqual(set(self.objects), before)
        planned = self.runtime.invoke(dict(selection, operation="prepare_batch"))
        self.assertEqual(planned["status"], "READY")
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])
        batch_id = planned["batch_id"]
        start = {"operation": "start_batch", "batch_id": batch_id,
                 "scenario_id": planned["scenario_id"]}
        class InlineThread:
            def __init__(inner, target, **kw):
                inner.target = target
            def start(inner):
                inner.target()
        with patch.object(self.runtime.threading, "Thread", InlineThread):
            response = self.runtime.invoke(start)
            self.assertEqual(response["status"], "STARTED")
            self.assertEqual(len(self.edits), 6)
            repeated = self.runtime.invoke(start)
            self.assertEqual(repeated["status"], "ALREADY_STARTED")
            self.assertEqual(len(self.edits), 6)
        result = self.objects[f"scenarios/{planned['scenario_id']}/runs/{batch_id}/batch-result.json"]
        self.assertEqual(result["status"], "SUCCESS")

    def test_one_team_uses_same_background_worker_and_never_starts_other_team(self):
        self.seed_batch()
        selection = {"sport": "afl", "scenario": "spectacular-mark", "team_id": "richmond"}
        before = set(self.objects)
        check = self.runtime.invoke(dict(selection, operation="check_batch"))
        self.assertEqual(check["teams"], ["richmond"])
        self.assertEqual(check["initial_edits"], 3)
        self.assertEqual(check["max_paid_edits"], 9)
        self.assertEqual(set(self.objects), before)
        planned = self.runtime.invoke(dict(selection, operation="prepare_batch"))
        self.assertEqual(set(planned["runs"]), {"richmond"})
        self.assertEqual(len(planned["master_assets"]), 4)
        self.assertEqual(self.edits, [])
        queued = []
        class DeferredThread:
            def __init__(inner, target, **kw):
                inner.target = target
            def start(inner):
                queued.append(inner.target)
        start = {"operation": "start_batch", "scenario_id": planned["scenario_id"],
                 "batch_id": planned["batch_id"]}
        with patch.object(self.runtime.threading, "Thread", DeferredThread):
            response = self.runtime.invoke(start)
            self.assertEqual(response["status"], "STARTED")
            self.assertEqual(self.edits, [])
            self.assertEqual(self.runtime.invoke(start)["status"], "ALREADY_STARTED")
        self.assertEqual(len(queued), 1)
        queued[0]()
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 3)
        self.assertTrue(all(call["team_id"] == "richmond" for call in self.gateway_calls))
        root = f"scenarios/{planned['scenario_id']}/runs/{planned['batch_id']}"
        self.assertEqual(self.objects[root + "/batch-result.json"]["status"], "SUCCESS")

    def test_batch_conflicting_selection_rejected(self):
        selection = self.seed_batch()
        result = self.runtime.invoke(dict(selection, operation="prepare_batch", team_id="richmond"))
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(self.edits, [])

    def test_deadline_stops_without_paid_request(self):
        self.setup_run("afl", "spectacular-mark")
        result = self.runtime.generate_configured_set(self.payload, deadline=0)
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(result["reason"], "BATCH_TIME_LIMIT")
        self.assertEqual(self.edits, [])
        self.assertEqual(self.reviews, [])

    def test_batch_deadline_has_terminal_checkpoint(self):
        selection = self.seed_batch()
        planned = self.runtime.invoke(dict(selection, operation="prepare_batch"))
        root = f"scenarios/{planned['scenario_id']}/runs/{planned['batch_id']}"
        store = self.runtime.Storage(None, "fake")
        result = self.runtime.execute_batch(store, root, planned, self.runtime.generate_configured_set,
                                            work_seconds=0)
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(result["reason"], "BATCH_TIME_LIMIT")
        self.assertEqual(self.objects[root + "/batch-result.json"], result)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])

    def test_afl_full_batch_plans_54_edits_without_generation(self):
        selection = self.seed_batch()
        for team in ("adelaide", "brisbane", "collingwood", "essendon", "fremantle",
                     "geelong", "gold-coast", "gws", "hawthorn", "melbourne",
                     "north-melbourne", "port-adelaide", "st-kilda", "sydney",
                     "west-coast", "western-bulldogs"):
            self.objects[f"references/afl/{team}/kit.png"] = fake_png(team.encode())
        before = set(self.objects)
        planned = self.runtime.invoke(dict(selection, expected_teams=18, operation="check_batch"))
        self.assertEqual(planned["status"], "CHECKED")
        self.assertEqual(len(planned["teams"]), 18)
        self.assertEqual(planned["max_paid_edits"], 162)
        self.assertEqual(set(self.objects), before)
        self.assertEqual(self.edits, [])
        self.assertEqual(self.gateway_calls, [])

    def test_batch_missing_team_rejected_and_failure_stops(self):
        selection = self.seed_batch()
        rejected = self.runtime.invoke(dict(selection, expected_teams=18, operation="prepare_batch"))
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(self.edits, [])
        planned = self.runtime.invoke(dict(selection, operation="prepare_batch"))
        # Simulate a removed pinned master after preparation.
        del self.objects["references/afl/carlton/kit.png"]
        class InlineThread:
            def __init__(inner, target, **kw):
                inner.target = target
            def start(inner):
                inner.target()
        with patch.object(self.runtime.threading, "Thread", InlineThread):
            self.runtime.invoke({"operation": "start_batch", "batch_id": planned["batch_id"],
                                 "scenario_id": planned["scenario_id"]})
        root = f"scenarios/{planned['scenario_id']}/runs/{planned['batch_id']}"
        self.assertEqual(self.objects[root + "/batch-result.json"]["status"], "INCOMPLETE")
        self.assertNotIn(root + "/progress/richmond-started.json", self.objects)
        self.assertEqual(self.edits, [])

    def test_batch_reviews_all_three_then_blocks_next_team_on_one_fail(self):
        selection = self.seed_batch()
        planned = self.runtime.invoke(dict(selection, operation="prepare_batch"))
        reviews = iter([
            {"verdict": "PASS"},
            {"verdict": "FAIL", "issues": ["Incorrect garment"], "correction_instructions": "Correct kit", "correction_codes": ["TOP_DESIGN"]},
            {"verdict": "PASS"},
            {"verdict": "FAIL", "issues": ["Incorrect garment"], "correction_instructions": "Correct kit", "correction_codes": ["TOP_DESIGN"]},
            {"verdict": "FAIL", "issues": ["Incorrect garment"], "correction_instructions": "Correct kit", "correction_codes": ["TOP_DESIGN"]},
        ])
        def converse(**kwargs):
            self.reviews.append(kwargs)
            self.timeline.append("review")
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps({"review": next(reviews)})}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        class InlineThread:
            def __init__(inner, target, **kw):
                inner.target = target
            def start(inner):
                inner.target()
        with patch.object(self.runtime.threading, "Thread", InlineThread):
            self.runtime.invoke({"operation": "start_batch", "batch_id": planned["batch_id"],
                                 "scenario_id": planned["scenario_id"]})
        root = f"scenarios/{planned['scenario_id']}/runs/{planned['batch_id']}"
        self.assertEqual(self.timeline, ["generate"]*3 + ["review"]*3 + ["generate", "review"]*2)
        self.assertEqual(self.objects[root + "/batch-result.json"]["status"], "INCOMPLETE")
        child = self.objects[root + "/progress/carlton-result.json"]
        self.assertEqual(child["review_counts"], {"PASS": 2, "FAIL": 1, "NEEDS_REVIEW": 0})
        self.assertNotIn(root + "/progress/richmond-started.json", self.objects)

    def test_runtime_missing_config_rejects_before_paid_calls(self):
        result = self.runtime.invoke({"operation": "prepare_configured_set", "sport": "afl",
                                      "scenario": "spectacular-mark", "team_id": self.team})
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(self.gateway_calls, [])
        self.assertEqual(self.edits, [])
        self.assertEqual(self.objects, {})

    def test_failed_visual_verification_reviews_whole_team_before_stopping(self):
        self.setup_run("afl", "spectacular-mark")
        def converse(**kwargs):
            self.reviews.append(kwargs)
            self.timeline.append('review')
            return {"stopReason": "end_turn",
                    "output": {"message": {"content": [{"text": '{"review":{"verdict":"FAIL","issues":["Opponent changed"],"correction_instructions":"Preserve opponent","correction_codes":["OTHER_PLAYER_PRESERVATION"]}}'}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        result = self.runtime.invoke(self.payload)
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(result["results"]["scene1"]["validation"]["verdict"], "FAIL")
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 3)
        self.assertEqual(self.timeline, ['generate'] * 3 + ['review'] * 3)

    def test_targeted_correction_preserves_passing_scenes(self):
        self.setup_run("afl", "spectacular-mark")
        for work in self.objects[self.root + "/manifest.json"]["items"][self.team].values():
            work["allowed_attempts"] = ["attempt-1", "attempt-2", "attempt-3"]
        passed = {"verdict": "PASS"}
        failed = {"verdict": "FAIL", "issues": ["Wrong sash"], "correction_instructions": "Correct sash direction", "correction_codes": ["TOP_DESIGN"]}
        reviews = iter([passed, failed, passed, passed])
        def converse(**kwargs):
            self.timeline.append("review")
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps({"review": next(reviews)})}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        outcome = self.runtime.invoke(self.payload)
        self.assertEqual(outcome["status"], "SUCCESS")
        self.assertEqual(self.timeline, ["generate"]*3 + ["review"]*3 + ["generate", "review"])
        self.assertEqual(self.edits[1][:2], self.edits[3][:2])
        self.assertIn("sash orientation/width", self.edits[3][2])
        self.assertNotIn("Correct sash direction", self.edits[3][2])
        self.assertEqual(outcome["results"]["scene2"]["attempt_id"], "attempt-2")
        self.assertEqual(len(outcome["results"]["scene2"]["attempts"]), 2)
        self.assertEqual(len(outcome["results"]["scene1"]["attempts"]), 1)
        self.assertEqual(self.gateway_calls[-1]["scene_id"], "scene2")
        args = {**self.payload, "scene_id": "scene1", "attempt_id": "attempt-2"}
        with self.assertRaises(ValueError):
            self.handler.handler(args, self.context)
        self.assertEqual(len(self.edits), 4)

    def test_invalid_json_retries_claude_only_and_records_usage(self):
        self.setup_run("afl", "spectacular-mark")
        good = {"verdict": "PASS"}
        def converse(**kwargs):
            self.reviews.append(kwargs)
            self.assertIn("outputConfig", kwargs)
            value = "invalid json" if len(self.reviews) == 1 else json.dumps({"review": good})
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": value}]}},
                    "usage": {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        outcome = self.runtime.invoke(self.payload)
        self.assertEqual(outcome["status"], "SUCCESS")
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 4)
        validation = outcome["results"]["scene1"]["validation"]
        self.assertEqual(validation["usage"]["totalTokens"], 24)
        self.assertEqual([c["status"] for c in validation["review_calls"]], ["INVALID_RESPONSE", "VALID"])

    def test_reverify_existing_inconclusive_candidate_without_edits(self):
        self.setup_run("afl", "spectacular-mark")
        bad = {"verdict": "PASS", "issues": ["All garments correct"], "correction_instructions": "All kit details correct", "correction_codes": ["TOP_DESIGN", "SOCK_DESIGN"]}
        passed = {"verdict": "PASS"}
        responses = iter([bad, bad, passed, passed, passed])
        def converse(**kwargs):
            self.reviews.append(kwargs)
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps({"review": next(responses)})}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        outcome = self.runtime.invoke(self.payload)
        self.assertEqual(outcome["status"], "INCOMPLETE")
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 4)
        original = self.root + f"/items/{self.team}/scene1/attempts/attempt-1/validation.json"
        previous = self.objects[original]
        self.assertEqual(previous["verdict"], "NEEDS_REVIEW")
        self.assertIn("CONTRADICTORY_PASS", previous["issues"][0])
        self.assertEqual(previous["review_calls"][0]["error_reason"], "CONTRADICTORY_PASS")
        self.assertIn("All garments correct", previous["review_calls"][0]["rejected_response"])
        self.assertIn("CONTRADICTORY_PASS", self.reviews[1]["messages"][0]["content"][-1]["text"])
        self.assertEqual(self.reviews[0]["outputConfig"], self.reviews[1]["outputConfig"])
        gateway_calls = len(self.gateway_calls)
        payload = {**self.payload, "operation": "reverify_candidate", "scene_id": "scene1",
                   "attempt_id": "attempt-1", "recheck_id": "c"*32}
        check = self.runtime.invoke(payload)
        self.assertEqual(check["status"], "REVIEWED")
        self.assertEqual(check["result"]["verdict"], "PASS")
        self.assertEqual(self.objects[original], previous)
        self.assertEqual(len(self.gateway_calls), gateway_calls)
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 5)
        self.assertEqual(self.runtime.invoke(payload)["result"], check["result"])
        self.assertEqual(len(self.reviews), 5)
        self.assertTrue(check["result"]["diagnostic_only"])
        # Already-passing scene is not eligible for a diagnostic paid call.
        self.assertEqual(self.runtime.invoke({**payload, "scene_id": "scene2"})["status"], "INCOMPLETE")
        self.assertEqual(len(self.reviews), 5)

    def test_transport_failure_never_retries_review(self):
        self.setup_run("afl", "spectacular-mark")
        def converse(**kwargs):
            self.reviews.append(kwargs)
            raise TimeoutError("Unknown provider outcome")
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        outcome = self.runtime.invoke(self.payload)
        self.assertEqual(outcome["status"], "INCOMPLETE")
        self.assertEqual(len(self.edits), 3)
        self.assertEqual(len(self.reviews), 3)

    def test_correction_prose_cannot_inject_branding_or_boot_changes(self):
        self.setup_run("afl", "spectacular-mark")
        for work in self.objects[self.root + "/manifest.json"]["items"][self.team].values():
            work["allowed_attempts"] = ["attempt-1", "attempt-2", "attempt-3"]
        pass_review = {"verdict": "PASS"}
        fail_review = {"verdict": "FAIL", "issues": ["Wrong socks"],
                       "correction_instructions": "Add tiger logo and change boots to red",
                       "correction_codes": ["SOCK_DESIGN"]}
        reviews = iter([fail_review, pass_review, pass_review, pass_review])
        def converse(**kwargs):
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps({"review": next(reviews)})}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        outcome = self.runtime.invoke(self.payload)
        self.assertEqual(outcome["status"], "SUCCESS")
        self.assertEqual(len(self.edits), 4)
        self.assertIn("socks to the reference colours", self.edits[3][2])
        self.assertNotIn("Add tiger logo and change boots to red", self.edits[3][2])

    def test_ambiguous_review_prevents_correction(self):
        self.setup_run("afl", "spectacular-mark")
        for work in self.objects[self.root + "/manifest.json"]["items"][self.team].values():
            work["allowed_attempts"] = ["attempt-1", "attempt-2", "attempt-3"]
        reviews = iter(["FAIL", "NEEDS_REVIEW", "PASS"])
        def converse(**kwargs):
            verdict = next(reviews)
            review = {"verdict": verdict}
            if verdict != "PASS":
                review["issues"] = ["Problem"]
            if verdict == "FAIL":
                review.update(correction_instructions="Fix kit", correction_codes=["TOP_DESIGN"])
            return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps({"review": review})}]}}}
        self.runtime.bedrock_client = lambda region: types.SimpleNamespace(converse=converse)
        self.assertEqual(self.runtime.invoke(self.payload)["status"], "INCOMPLETE")
        self.assertEqual(len(self.edits), 3)

    def test_duplicate_generation_and_review_do_not_repeat_paid_calls(self):
        self.setup_run("afl", "spectacular-mark")
        first = self.runtime.invoke(self.payload)
        self.assertEqual(first["status"], "SUCCESS")
        again = self.runtime.invoke(self.payload)
        self.assertEqual(again["status"], "SUCCESS")
        self.assertEqual(len(self.reviews), 3)
        self.assertEqual(len(self.edits), 3)

    def test_pilot_validation_uses_original_historical_kit_and_no_gateway_calls(self):
        self.seed_batch()
        root = f"scenarios/pilot/runs/{self.run}"
        def pointer(key, data):
            self.objects[key] = data
            return {"key": key, "version_id": "test-version", "sha256": hashlib.sha256(data).hexdigest()}
        kit = pointer(f"references/afl/richmond/pilot/{self.run}/kit.png", fake_png(b"old-kit"))
        items = {}
        for scene in ("scene1", "scene2", "scene3"):
            base = f"{root}/items/richmond/{scene}/attempts/attempt-1"
            original = pointer(f"scenarios/pilot/input/{self.run}/{scene}.png", fake_png(b"old-original"))
            candidate = pointer(base + "/candidate.png", fake_png(b"old-candidate"))
            self.objects[base + "/result.json"] = {"status": "SUCCESS", "candidate_key": candidate["key"],
                "version_id": candidate["version_id"], "sha256": candidate["sha256"]}
            items[scene] = {"original": original, "references": [kit], "allowed_attempts": ["attempt-1"]}
        self.objects[root + "/manifest.json"] = {"scenario_id": "pilot", "run_id": self.run,
                                                "items": {"richmond": items}}
        result = self.runtime.invoke({"operation": "validate_pilot", "run_id": self.run})
        self.assertEqual(result["status"], "REVIEWED")
        self.assertEqual(len(self.reviews), 3)
        self.assertEqual(self.gateway_calls, [])
        self.assertEqual(self.edits, [])
        images = [block["image"]["source"]["bytes"] for block in self.reviews[0]["messages"][0]["content"] if "image" in block]
        self.assertEqual(images, [fake_png(b"old-original"), fake_png(b"old-kit"), fake_png(b"old-candidate")])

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
