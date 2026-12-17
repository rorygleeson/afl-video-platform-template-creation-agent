import types
import tempfile
import json
import hashlib
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.batch_client import run_batch, validate_response, download_results

class BatchClientTests(unittest.TestCase):
    def batch(self):
        return {"status": "READY", "batch_id": "a"*32, "sport": "afl",
                "scenario_id": "afl--spectacular-mark", "teams": ["richmond"],
                "scenes": [{"id": "scene1", "filename": "scene1.png"}],
                "initial_edits": 1, "max_paid_edits": 3, "max_paid_reviews": 6}

    def args(self, **kwargs):
        return types.SimpleNamespace(**{**dict(team="richmond", all_teams=False,
            sport="afl", scenario="spectacular-mark", expected_teams=None,
            scene=None, batch_id=None, check_assets=False), **kwargs})

    def test_single_team_launcher_only_submits_background_start(self):
        batch = self.batch()
        invoke = Mock(side_effect=[batch, {"status": "STARTED", "batch_id": batch["batch_id"]}])
        with patch("scripts.batch_client.monitor") as monitor, patch("builtins.input", return_value="y"), patch("builtins.print"):
            run_batch(self.args(), invoke, Mock(), "bucket", batch["scenario_id"], Path("unused"))
        self.assertEqual([c.args[0]["operation"] for c in invoke.call_args_list],
                         ["prepare_batch", "start_batch"])
        self.assertEqual(invoke.call_args_list[0].args[0]["team_id"], "richmond")
        self.assertNotIn("all_teams", invoke.call_args_list[0].args[0])
        monitor.assert_called_once()

    def test_start_timeout_does_not_repeat(self):
        batch = self.batch()
        invoke = Mock(side_effect=[batch, TimeoutError("start unknown")])
        with patch("scripts.batch_client.monitor") as monitor, patch("builtins.input", return_value="y"), patch("builtins.print"):
            run_batch(self.args(), invoke, Mock(), "bucket", batch["scenario_id"], Path("unused"))
        self.assertEqual(invoke.call_count, 2)
        monitor.assert_not_called()

    def test_single_team_response_scope_is_checked(self):
        batch = self.batch()
        batch["teams"] = ["carlton"]
        with self.assertRaises(ValueError):
            validate_response(batch, batch["scenario_id"], "afl", team="richmond")

    def test_reattach_never_invokes_runtime(self):
        batch = self.batch()
        invoke = Mock()
        with patch("scripts.batch_client.read_json", return_value=batch), patch("scripts.batch_client.monitor") as monitor:
            run_batch(self.args(team=None, batch_id=batch["batch_id"]), invoke, Mock(), "bucket",
                      batch["scenario_id"], Path("unused"))
        invoke.assert_not_called()
        monitor.assert_called_once()


    def test_without_terminal_success_local_report_is_incomplete(self):
        batch = self.batch()
        run = "b"*32
        batch["runs"] = {"richmond": run}
        batch["scenes"][0]["prompt_sha256"] = "prompt"
        base = "attempts/attempt-1"
        image = b"candidate"
        result = {"status": "SUCCESS", "candidate_key": base + "/candidate.png",
                  "version_id": "version", "sha256": hashlib.sha256(image).hexdigest(),
                  "prompt_sha256": "prompt", "validation": {"verdict": "PASS"}}
        s3 = Mock()
        s3.download_file.side_effect = lambda bucket, key, path, **kwargs: Path(path).write_bytes(image)
        with tempfile.TemporaryDirectory() as directory, patch("scripts.batch_client.collect_scene",
                return_value=(result, base)), patch("builtins.print"):
            root = Path(directory)
            download_results(s3, "bucket", batch["scenario_id"], root, batch)
            report = root / "output" / batch["batch_id"] / "report.json"
            self.assertEqual(json.loads(report.read_text())["status"], "INCOMPLETE")
            download_results(s3, "bucket", batch["scenario_id"], root, batch,
                             {"status": "SUCCESS", "batch_id": batch["batch_id"]})
            self.assertEqual(json.loads(report.read_text())["status"], "SUCCESS")
