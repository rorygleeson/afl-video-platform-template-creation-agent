"""Generate a configured scenario for one or all teams; never retry uncertain edits."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import uuid
import threading
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from tools.scenario_config import storage_id, identifier, MAX_SCENES
from scripts.review_results import attach_review


def monitor_progress(session, bucket, root, stop, team, scenes):
    """Read-only progress; never initiate or retry image generation."""
    s3 = session.client("s3", config=Config(connect_timeout=3, read_timeout=5,
                        retries={"total_max_attempts": 1}))
    started = time.monotonic()
    while not stop.is_set():
        try:
            states = []
            for scene in scenes:
                base = f"{root}/items/{team}/{scene}/attempts/attempt-1/"
                keys = {o["Key"] for o in s3.list_objects_v2(
                    Bucket=bucket, Prefix=base).get("Contents", [])}
                if base + "result.json" in keys:
                    with s3.get_object(Bucket=bucket, Key=base + "result.json")["Body"] as body:
                        status = json.load(body).get("status", "UNKNOWN")
                    if status == "SUCCESS":
                        if base + "validation.json" in keys:
                            with s3.get_object(Bucket=bucket, Key=base + "validation.json")["Body"] as body:
                                status = "CLAUDE " + json.load(body).get("verdict", "UNKNOWN")
                        else:
                            status = "GENERATED; reviewing"
                elif base + "candidate.png" in keys:
                    status = "SAVED; awaiting result"
                elif base + "request.json" in keys:
                    status = "IN PROGRESS"
                else:
                    status = "NOT STARTED"
                states.append(f"{scene}: {status}")
            print(f"[{int(time.monotonic()-started)}s] " + " | ".join(states), flush=True)
        except Exception as exc:
            print(f"Progress unavailable ({type(exc).__name__}); invocation unchanged.", flush=True)
        stop.wait(5)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime-arn", required=True)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--sport", required=True)
    p.add_argument("--scenario", required=True)
    teams = p.add_mutually_exclusive_group(required=True)
    teams.add_argument("--team")
    teams.add_argument("--all-teams", action="store_true")
    p.add_argument("--expected-teams", type=int, help="Reject if discovered master team count differs")
    p.add_argument("--batch-id", help="Reattach to an existing all-team batch; read-only")
    p.add_argument("--scene", action="append", help="Select scene(s); repeat for a batch")
    p.add_argument("--plan", "--check-assets", dest="check_assets", action="store_true",
                   help="Ask Runtime to check S3 configuration and master assets; no writes or model calls")
    args = p.parse_args()
    try:
        team = identifier(args.team) if args.team else None
        scenario = storage_id(args.sport, args.scenario)
    except ValueError as exc:
        p.error(str(exc))
    if not args.all_teams and (args.batch_id or args.expected_teams is not None):
        p.error("--batch-id and --expected-teams require --all-teams")
    if args.batch_id and (args.check_assets or args.scene or args.expected_teams is not None):
        p.error("--batch-id only reattaches to an existing batch")
    scenario_dir = Path("scenarios") / args.sport / args.scenario
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    prefix = f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"
    if not args.runtime_arn.startswith(prefix):
        p.error("Runtime ARN must identify this account's template agent")
    bucket = f"afl-template-agent-{account}-{args.region}"
    client = session.client("bedrock-agentcore", config=Config(
        read_timeout=330 * MAX_SCENES + 120, retries={"total_max_attempts": 1}))
    def invoke(payload):
        response = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
            contentType="application/json", accept="application/json",
            payload=json.dumps(payload).encode())
        with response["response"] as stream:
            return json.load(stream)
    if args.all_teams:
        from scripts.batch_client import run_batch
        try:
            run_batch(args, invoke, session, bucket, scenario, scenario_dir)
        except Exception as exc:
            p.error(f"Batch client stopped: {exc}. Never repeat an uncertain batch.")
        return
    check_only = args.check_assets
    selection = {"operation": "check_configured_set" if check_only else "prepare_configured_set",
                 "sport": args.sport, "scenario": args.scenario, "team_id": team}
    if args.scene:
        selection["scenes"] = args.scene
    print("AgentCore Runtime is checking S3 configuration and master images.", flush=True)
    try:
        prepared = invoke(selection)
    except Exception as exc:
        p.error(f"Runtime preparation unavailable: {type(exc).__name__}. No generation was requested.")
    if prepared.get("status") != ("CHECKED" if check_only else "READY"):
        p.error(f"Runtime did not prepare the run: {prepared}")
    if (prepared.get("sport") != args.sport or prepared.get("scenario_id") != scenario
            or prepared.get("team_id") != team):
        p.error("Runtime returned mismatched selection")
    metadata = {item["id"]: item for item in prepared["scenes"]}
    scenes = list(metadata)
    if not 1 <= len(scenes) <= MAX_SCENES or prepared.get("max_paid_edits") != len(scenes):
        p.error("Runtime returned invalid generation scope")
    for scene, item in metadata.items():
        identifier(scene)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.png", item["filename"], re.I):
            p.error("Runtime returned invalid filename")
    for asset in prepared["master_assets"]:
        print(f"Verified by Runtime: {asset['key']} (version {asset['version_id']})")
    if check_only:
        print("All selected assets verified by AgentCore Runtime. No writes or generation.")
        return
    run = prepared.get("run_id")
    if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
        p.error("Invalid run ID returned by Runtime")
    root = f"scenarios/{scenario}/runs/{run}"
    print(f"Account {account}; {args.sport}/{args.scenario}/{team}; up to {len(scenes)} paid edits; run {run}")
    print(f"Up to {len(scenes)} additional paid Claude reviews.")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        print("Cancelled. Prepared manifest remains; no image generation requested.")
        return
    s3 = session.client("s3")
    print("Invoking AgentCore Runtime via AWS API. Runtime calls Gateway MCP sequentially.")
    print("Do not retry an uncertain run.")
    stop = threading.Event()
    monitor = threading.Thread(target=monitor_progress, args=(session, bucket, root, stop, team, scenes), daemon=True)
    monitor.start()
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
            contentType="application/json", accept="application/json",
            payload=json.dumps({"operation": "generate_configured_set", "run_id": run,
                "scenario_id": scenario, "team_id": team}).encode())
        with response["response"] as stream:
            print("Runtime response:", stream.read().decode())
    except Exception as exc:
        print("Runtime outcome uncertain:", type(exc).__name__)
    finally:
        stop.set()
        monitor.join(timeout=1)
    output = scenario_dir / "output" / run / team
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    known = 0
    for scene in scenes:
        base = f"{root}/items/{team}/{scene}/attempts/attempt-1"
        try:
            with s3.get_object(Bucket=bucket, Key=base + "/result.json")["Body"] as body:
                result = json.load(body)
        except ClientError as exc:
            results[scene] = {"status": "NO_READABLE_RESULT", "code": exc.response["Error"]["Code"]}
            continue
        results[scene] = result
        usage = result.get("usage") or {}
        if all(isinstance(usage.get(k), int) for k in totals):
            known += 1
            for k in totals:
                totals[k] += usage[k]
        if result.get("status") == "SUCCESS":
            attach_review(s3, bucket, base, result, metadata[scene]["prompt_sha256"])
            path = output / metadata[scene]["filename"]
            try:
                if (result.get("candidate_key") != base + "/candidate.png"
                        or not result.get("version_id")
                        or result.get("prompt_sha256") != metadata[scene]["prompt_sha256"]):
                    raise ValueError("Candidate metadata mismatch")
                s3.download_file(bucket, result["candidate_key"], str(path),
                                 ExtraArgs={"VersionId": result["version_id"]})
                if hashlib.sha256(path.read_bytes()).hexdigest() != result["sha256"]:
                    path.unlink()
                    raise ValueError("Candidate checksum mismatch")
                print(f"Candidate: {path}")
            except Exception as exc:
                result["download_error"] = type(exc).__name__
    complete = all(results[s].get("status") == "SUCCESS" and
                   not results[s].get("download_error") and
                   results[s].get("validation", {}).get("verdict") == "PASS" for s in scenes)
    report = {"run_id": run, "sport": args.sport, "scenario": args.scenario, "team": team,
              "prompt_sha256": {s: metadata[s]["prompt_sha256"] for s in scenes}, "status": "SUCCESS" if complete else "INCOMPLETE",
              "results": results, "known_usage_totals": totals,
              "scenes_with_known_usage": known, "production_approved": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("Candidates only: no visual approval, production export or automatic retry.")
    if not complete:
        print(f"Inspect S3 run {run} before any further paid requests.")


if __name__ == "__main__":
    main()

