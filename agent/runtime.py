"""AgentCore orchestration, generation and conservative Claude visual verification."""
import os
import re
import json
import threading
import time
import boto3
from tools.s3_storage import Storage
from tools.scenario_config import configured_manifest, load_config_from, ATTEMPTS, REVIEW_POLICY_VERSION, identifier
from tools.master_assets import pin_json
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from agent.strands_agent import probe
from agent.preparation import prepare, CONFIG_PREFIX
from agent.validator import validate_candidate, bedrock_client
from agent.events import event
from agent.batch import prepare_batch, validate_batch, execute_batch, MAX_BATCH_WORK_SECONDS
from tools.gateway_client import GatewayClient

app = BedrockAgentCoreApp()

def generate_configured_set(payload, *, deadline=None):
    operation = "generate_configured_set"
    run = payload.get("run_id")
    scenario = payload.get("scenario_id")
    team = payload.get("team_id")
    if (not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run)
            or not isinstance(scenario, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", scenario)):
        return {"status": "REJECTED", "reason": "Invalid run or scenario ID"}
    region = os.environ["WORKSPACE_REGION"]
    try:
        account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
        bucket = f"afl-template-agent-{account}-{region}"
        store = Storage(boto3.client("s3", region_name=region), bucket)
        manifest = store.read_json(f"scenarios/{scenario}/runs/{run}/manifest.json")
        _, scenes = configured_manifest(manifest, scenario, run, team)
        if manifest.get("batch_id") and deadline is None:
            raise ValueError("Batch child must be executed by the background worker")
    except Exception as exc:
        return {"status": "REJECTED", "reason": type(exc).__name__}
    client = GatewayClient(os.environ["GATEWAY_URL"], region)
    try:
        check = client.generate_team_image({"scenario_id": scenario, "run_id": run,
            "team_id": team, "scene_id": scenes[0], "attempt_id": "config-probe"})
        if check.get("isError") or json.loads(check["content"][0]["text"]) != {"status": "CONFIG_READY", "schema_version": 2, "max_attempts": len(ATTEMPTS), "review_policy": REVIEW_POLICY_VERSION}:
            raise ValueError("Incompatible Lambda")
    except Exception as exc:
        return {"status": "REJECTED", "reason": "Configured Lambda preflight failed: " + type(exc).__name__}
    results = {}
    history = {scene: {} for scene in scenes}
    scope = {"scenario_id": scenario, "run_id": run, "team_id": team}
    if manifest.get("batch_id"):
        scope["batch_id"] = manifest["batch_id"]
    team_started = time.monotonic()

    def generate(scene, attempt):
        started = time.monotonic()
        event("image_generation_started", **scope, scene_id=scene, attempt_id=attempt)
        try:
            response = client.generate_team_image({"scenario_id": scenario, "run_id": run,
                "team_id": team, "scene_id": scene, "attempt_id": attempt})
            result = json.loads(response["content"][0]["text"])
            if response.get("isError") or not isinstance(result, dict):
                raise ValueError("Invalid MCP result")
        except Exception as exc:
            result = {"status": "UNCERTAIN", "error_type": type(exc).__name__}
        result["attempt_id"] = attempt
        history[scene][attempt] = result
        results[scene] = result
        event("image_generation_finished", **scope, scene_id=scene, attempt_id=attempt,
              status=result.get("status"), error_type=result.get("error_type"),
              started=started, usage=result.get("usage"))
        return result.get("status") == "SUCCESS"

    def review(scene, attempt):
        started = time.monotonic()
        event("image_review_started", **scope, scene_id=scene, attempt_id=attempt)
        try:
            verification = validate_candidate(store, bedrock_client(region), os.environ["CLAUDE_MODEL_ID"],
                scenario, run, manifest["sport"], team, scene, manifest["items"][team][scene], attempt=attempt)
        except Exception as exc:
            verification = {"verdict": "NEEDS_REVIEW", "issues": [type(exc).__name__]}
        results[scene]["validation"] = verification
        event("image_review_finished", **scope, scene_id=scene, attempt_id=attempt,
              verdict=verification.get("verdict"), issue_count=len(verification.get("issues", [])),
              started=started, usage=verification.get("usage"))

    def time_available():
        return deadline is None or time.monotonic() < deadline

    def finish(reason=None):
        counts = {verdict: sum(r.get("validation", {}).get("verdict") == verdict for r in results.values())
                  for verdict in ("PASS", "FAIL", "NEEDS_REVIEW")}
        status = "SUCCESS" if counts["PASS"] == len(scenes) else "INCOMPLETE"
        event("team_finished", **scope, status=status, **counts, started=team_started)
        return {"status": status, "operation": operation, "run_id": run,
                **({"reason": reason} if reason else {}),
                "results": {scene: {**result, "attempts": history[scene]} for scene, result in results.items()},
                "review_counts": counts}

    event("team_generation_started", **scope, scene_count=len(scenes))
    for scene in scenes:
        if not time_available():
            return finish("BATCH_TIME_LIMIT")
        if not generate(scene, ATTEMPTS[0]):
            return finish()
    event("team_generation_finished", **scope, scene_count=len(scenes), started=team_started)
    review_started = time.monotonic()
    event("team_review_started", **scope, scene_count=len(scenes))
    for scene in scenes:
        if not time_available():
            return finish("BATCH_TIME_LIMIT")
        review(scene, ATTEMPTS[0])
    event("team_review_finished", **scope, started=review_started)

    # Assess the entire team first; ambiguity blocks further spending.
    for attempt in ATTEMPTS[1:]:
        if any(r.get("validation", {}).get("verdict") == "NEEDS_REVIEW" for r in results.values()):
            break
        for scene in scenes:
            work = manifest["items"][team][scene]
            if (results[scene].get("validation", {}).get("verdict") != "FAIL"
                    or attempt not in work["allowed_attempts"]):
                continue
            if not time_available():
                return finish("BATCH_TIME_LIMIT")
            event("image_correction_started", **scope, scene_id=scene, attempt_id=attempt)
            if not generate(scene, attempt):
                return finish()
            if not time_available():
                return finish("BATCH_TIME_LIMIT")
            review(scene, attempt)
            if results[scene]["validation"].get("verdict") == "NEEDS_REVIEW":
                return finish()
    return finish()

@app.entrypoint
def invoke(payload):
    operation = payload.get("operation")
    if operation == "health":
        return {"status": "SUCCESS", "operation": operation}
    if operation == "claude":
        return {"status": "SUCCESS", "operation": operation, **probe()}
    if operation == "discover":
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        return {"status": "SUCCESS", "operation": operation, **client.discover()}
    if operation in ("prepare_batch", "check_batch", "start_batch"):
        region = os.environ["WORKSPACE_REGION"]
        try:
            account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
            bucket = f"afl-template-agent-{account}-{region}"
            s3 = boto3.client("s3", region_name=region)
            store = Storage(s3, bucket)
            if operation != "start_batch":
                return prepare_batch(s3, store, bucket, payload, persist=operation == "prepare_batch")
            root, batch = validate_batch(store, payload.get("scenario_id"), payload.get("batch_id"))
            work_seconds = int(os.environ.get("BATCH_WORK_SECONDS", str(MAX_BATCH_WORK_SECONDS)))
            if not 1 <= work_seconds <= MAX_BATCH_WORK_SECONDS:
                raise ValueError("Invalid BATCH_WORK_SECONDS")
            if not store.claim(root + "/batch-start.json", {"batch_id": batch["batch_id"]}):
                return {"status": "ALREADY_STARTED", "batch_id": batch["batch_id"]}
            # Track background work while the invocation returns promptly.
            task_id = app.add_async_task("template_batch")
            def worker():
                try:
                    execute_batch(store, root, batch, generate_configured_set, work_seconds=work_seconds)
                finally:
                    app.complete_async_task(task_id)
            try:
                threading.Thread(target=worker, daemon=True).start()
            except Exception:
                app.complete_async_task(task_id)
                raise
            return {"status": "STARTED", "batch_id": batch["batch_id"]}
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            return {"status": "REJECTED", "reason": reason}
    if operation in ("prepare_configured_set", "check_configured_set"):
        region = os.environ["WORKSPACE_REGION"]
        try:
            account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
            bucket = f"afl-template-agent-{account}-{region}"
            s3 = boto3.client("s3", region_name=region)
            return prepare(s3, Storage(s3, bucket), bucket, payload,
                           persist=operation == "prepare_configured_set")
        except Exception as exc:
            # Return safe diagnostics without upstream bodies or credentials.
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code:
                reason = f"{reason}: {code}"
            return {"status": "REJECTED", "reason": reason}
    if operation == "generate_configured_set":
        return generate_configured_set(payload)
    if operation == "reverify_candidate":
        # Explicit diagnostic only: never call Gateway, Lambda or OpenAI.
        run, recheck = payload.get("run_id"), payload.get("recheck_id")
        scenario, attempt = payload.get("scenario_id"), payload.get("attempt_id")
        if (not isinstance(run, str) or not re.fullmatch("[0-9a-f]{32}", run)
                or not isinstance(recheck, str) or not re.fullmatch("[0-9a-f]{32}", recheck)
                or not isinstance(scenario, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,79}", scenario)
                or attempt not in ATTEMPTS):
            return {"status": "REJECTED", "reason": "Invalid recheck identifiers"}
        region = os.environ["WORKSPACE_REGION"]
        try:
            team, scene = identifier(payload.get("team_id")), identifier(payload.get("scene_id"))
            account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
            store = Storage(boto3.client("s3", region_name=region),
                            f"afl-template-agent-{account}-{region}")
            root = f"scenarios/{scenario}/runs/{run}"
            manifest = store.read_json(root + "/manifest.json")
            sport, scenes = configured_manifest(manifest, scenario, run, team)
            if scene not in scenes:
                raise ValueError("Scene not authorised")
            if manifest.get("batch_id"):
                batch_id = manifest["batch_id"]
                if not isinstance(batch_id, str) or not re.fullmatch("[0-9a-f]{32}", batch_id):
                    raise ValueError("Invalid batch ID")
                batch_result = store.read_json(f"scenarios/{scenario}/runs/{batch_id}/batch-result.json")
                if batch_result.get("batch_id") != batch_id or batch_result.get("status") not in ("SUCCESS", "INCOMPLETE", "UNCERTAIN"):
                    raise ValueError("Original batch not terminal")
            work = manifest["items"][team][scene]
            if attempt not in work["allowed_attempts"]:
                raise ValueError("Attempt not authorised")
            outcome = validate_candidate(store, bedrock_client(region), os.environ["CLAUDE_MODEL_ID"],
                           scenario, run, sport, team, scene, work, attempt=attempt, recheck_id=recheck)
            event("diagnostic_review_finished", scenario_id=scenario, run_id=run, team_id=team,
                  scene_id=scene, attempt_id=attempt, recheck_id=recheck, verdict=outcome.get("verdict"),
                  usage=outcome.get("usage"))
            return {"status": "REVIEWED", "recheck_id": recheck, "result": outcome,
                    "production_approved": False}
        except Exception as exc:
            return {"status": "INCOMPLETE", "recheck_id": recheck, "reason": type(exc).__name__}
    if operation == "validate_pilot":
        run = payload.get("run_id")
        if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
            return {"status": "REJECTED", "reason": "Invalid pilot run ID"}
        region = os.environ["WORKSPACE_REGION"]
        try:
            account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
            bucket = f"afl-template-agent-{account}-{region}"
            s3 = boto3.client("s3", region_name=region)
            store = Storage(s3, bucket)
            manifest = store.read_json(f"scenarios/pilot/runs/{run}/manifest.json")
            if manifest["scenario_id"] != "pilot" or manifest["run_id"] != run:
                raise ValueError("Pilot manifest mismatch")
            config = load_config_from(lambda path: pin_json(s3, bucket, CONFIG_PREFIX + path)[0],
                                      "afl", "spectacular-mark")
            model = os.environ["CLAUDE_MODEL_ID"]
            results = {}
            for scene in ("scene1", "scene2", "scene3"):
                work = dict(manifest["items"]["richmond"][scene],
                            prompt_layers=config[scene]["prompt_layers"])
                try:
                    results[scene] = validate_candidate(store, bedrock_client(region), model,
                                        "pilot", run, "afl", "richmond", scene, work, legacy=True)
                except Exception as exc:
                    results[scene] = {"verdict": "NEEDS_REVIEW", "issues": [type(exc).__name__]}
            return {"status": "REVIEWED", "run_id": run, "results": results}
        except Exception as exc:
            return {"status": "REJECTED", "reason": type(exc).__name__}
    if operation == "generate_team_set":
        run = payload.get("run_id")
        if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
            return {"status": "REJECTED", "reason": "Invalid pilot run ID"}
        if payload.get("team_id") != "richmond" or payload.get("scenario_id") != "pilot":
            return {"status": "REJECTED", "reason": "Only Richmond pilot is enabled"}
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        results = {}
        for scene in ("scene1", "scene2", "scene3"):
            arguments = {"scenario_id": "pilot", "run_id": run,
                         "team_id": "richmond", "scene_id": scene,
                         "attempt_id": "attempt-1",
                         "editing_instructions": "Match the approved Richmond kit reference."}
            try:
                response = client.generate_team_image(arguments)
                result = json.loads(response["content"][0]["text"])
                if response.get("isError") or not isinstance(result, dict):
                    raise ValueError("Invalid MCP result")
                results[scene] = result
            except Exception as exc:
                results[scene] = {"status": "UNCERTAIN", "error_type": type(exc).__name__}
            # Stop on any unsuccessful attempt; do not incur further charges.
            if results[scene].get("status") != "SUCCESS":
                break
        return {"status": "SUCCESS" if len(results) == 3 and all(
                    r.get("status") == "SUCCESS" for r in results.values()) else "INCOMPLETE",
                "operation": operation, "run_id": run, "results": results}
    if operation == "image_smoke":
        run = payload.get("run_id")
        if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
            return {"status": "REJECTED", "reason": "Invalid smoke-test run ID"}
        # Fixed scope: one Richmond scene, one authorized attempt, existing manifest.
        arguments = {"scenario_id": "smoke-test", "run_id": run,
                     "team_id": "richmond", "scene_id": "scene1",
                     "attempt_id": "attempt-1",
                     "editing_instructions": "Match the approved Richmond kit reference."}
        client = GatewayClient(os.environ["GATEWAY_URL"], os.environ["WORKSPACE_REGION"])
        try:
            result = client.generate_team_image(arguments)
        except Exception as exc:
            # A timeout may leave an in-flight paid request. Never retry automatically.
            return {"status": "UNCERTAIN", "operation": operation,
                    "run_id": run, "error_type": type(exc).__name__}
        return {"status": "MCP_ERROR" if result.get("isError") else "MCP_RETURNED",
                "operation": operation, "run_id": run, "mcp_result": result}
    return {"status": "REJECTED", "reason": "Use health, claude, discover, image_smoke, generate_team_set, prepare_configured_set, check_configured_set or generate_configured_set"}

if __name__ == "__main__":
    app.run()

