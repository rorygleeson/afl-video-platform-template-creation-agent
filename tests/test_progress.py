import io
import json
import unittest
from unittest.mock import patch
from agent.events import event
from scripts.review_results import scene_status, usage_summary, collect_scene, latest_scene_status


class ProgressTests(unittest.TestCase):
    def test_status_distinguishes_generated_from_reviewing(self):
        base = "run/scene/"
        class S3:
            def get_object(self, **kwargs):
                return {"Body": io.BytesIO(json.dumps({"status": "SUCCESS", "verdict": "PASS"}).encode())}
        self.assertEqual(scene_status(S3(), "bucket", base, {base + "result.json"}), "GENERATED; awaiting team review")
        self.assertEqual(scene_status(S3(), "bucket", base, {base + "validation-request.json"}), "CLAUDE REVIEWING")
        self.assertEqual(scene_status(S3(), "bucket", base, {base + "validation.json"}), "CLAUDE PASS")

    def test_usage_totals_separate_and_unknown_not_counted(self):
        result = usage_summary([{"usage": {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14},
                                 "validation": {"usage": {"inputTokens": 5, "outputTokens": 3, "totalTokens": 8}}},
                                {"status": "UNCERTAIN"}])
        self.assertEqual(result["openai_known_usage"]["total_tokens"], 14)
        self.assertEqual(result["bedrock_known_usage"]["totalTokens"], 8)
        self.assertEqual(result["openai_attempts_with_known_usage"], 1)
        self.assertEqual(result["bedrock_attempts_with_known_usage"], 1)

    def test_latest_attempt_and_all_usage(self):
        prefix = "run/scene/attempts/"
        objects = {}
        for attempt, verdict in [("attempt-1", "FAIL"), ("attempt-2", "PASS")]:
            base = prefix + attempt
            candidate = {"key": base + "/candidate.png", "version_id": "v", "sha256": "hash"}
            objects[base + "/result.json"] = {"status": "SUCCESS", "attempt_id": attempt,
                "candidate_key": candidate["key"], "version_id": "v", "sha256": "hash",
                "usage": {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14}}
            objects[base + "/validation.json"] = {"candidate": candidate,
                "prompt_layers_sha256": "p", "verdict": verdict,
                "usage": {"inputTokens": 5, "outputTokens": 3, "totalTokens": 8}}
        class S3:
            def get_paginator(self, name):
                return self
            def paginate(self, **kwargs):
                return [{"Contents": [{"Key": key} for key in objects]}]
            def get_object(self, **kwargs):
                return {"Body": io.BytesIO(json.dumps(objects[kwargs["Key"]]).encode())}
        result, base = collect_scene(S3(), "bucket", prefix, "p")
        self.assertEqual(base, prefix + "attempt-2")
        self.assertEqual(result["validation"]["verdict"], "PASS")
        self.assertEqual(usage_summary([result])["openai_known_usage"]["total_tokens"], 28)
        self.assertEqual(usage_summary([result])["bedrock_known_usage"]["totalTokens"], 16)
        self.assertEqual(latest_scene_status(S3(), "bucket", prefix, objects), "attempt-2: CLAUDE PASS")
        objects[prefix + "attempt-3/request.json"] = {}
        result, base = collect_scene(S3(), "bucket", prefix, "p")
        self.assertEqual(result["status"], "NO_READABLE_RESULT")
        self.assertEqual(base, prefix + "attempt-3")

    def test_structured_logging_has_correlation_and_usage(self):
        with patch("builtins.print") as output:
            event("image_review_finished", run_id="run", team_id="richmond", scene_id="scene1",
                  verdict="PASS", usage={"inputTokens": 3, "extra": {"ignored": 1}})
            value = json.loads(output.call_args.args[0])
        self.assertEqual(value["event"], "image_review_finished")
        self.assertEqual(value["team_id"], "richmond")
        self.assertEqual(value["usage"], {"inputTokens": 3})
