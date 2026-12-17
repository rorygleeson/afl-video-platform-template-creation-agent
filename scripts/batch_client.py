"""Thin client for an AgentCore background batch; poll/download only after start."""
import hashlib
import json
import re
import time
from botocore.exceptions import ClientError
from tools.scenario_config import identifier
from scripts.review_results import attach_review, scene_status, usage_summary

POLL_SECONDS = 10
MAX_POLL_SECONDS = 8 * 3600


def read_json(s3, bucket, key):
    with s3.get_object(Bucket=bucket, Key=key)["Body"] as body:
        return json.load(body)


def list_keys(s3, bucket, prefix):
    return {obj["Key"] for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix) for obj in page.get("Contents", [])}


def validate_response(batch, scenario, sport, expected=None):
    teams = batch["teams"]
    scenes = batch["scenes"]
    if (batch["scenario_id"] != scenario or batch["sport"] != sport or not teams
            or len(set(teams)) != len(teams) or not scenes
            or batch["max_paid_edits"] != len(teams)*len(scenes)
            or (expected is not None and len(teams) != expected)):
        raise ValueError("Runtime returned invalid batch scope")
    for team in teams:
        identifier(team)
    for scene in scenes:
        identifier(scene["id"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.png", scene["filename"], re.I):
            raise ValueError("Invalid scene filename")


def download_results(s3, bucket, scenario, scenario_dir, batch):
    output = scenario_dir / "output" / batch["batch_id"]
    output.mkdir(parents=True, exist_ok=True)
    all_results = {}
    for team in batch["teams"]:
        run = batch["runs"][team]
        if not re.fullmatch("[0-9a-f]{32}", run):
            raise ValueError("Invalid child run ID")
        for scene in batch["scenes"]:
            sid = scene["id"]
            base = f"scenarios/{scenario}/runs/{run}/items/{team}/{sid}/attempts/attempt-1"
            try:
                result = read_json(s3, bucket, base + "/result.json")
            except ClientError as exc:
                all_results[f"{team}/{sid}"] = {"status": "NO_READABLE_RESULT",
                                              "code": exc.response["Error"]["Code"]}
                continue
            all_results[f"{team}/{sid}"] = result
            if result.get("status") != "SUCCESS":
                continue
            attach_review(s3, bucket, base, result, scene["prompt_sha256"])
            try:
                if (result.get("candidate_key") != base + "/candidate.png"
                        or not result.get("version_id")
                        or result.get("prompt_sha256") != scene["prompt_sha256"]):
                    raise ValueError("Candidate metadata mismatch")
                path = output / team / scene["filename"]
                path.parent.mkdir(parents=True, exist_ok=True)
                s3.download_file(bucket, result["candidate_key"], str(path),
                                 ExtraArgs={"VersionId": result["version_id"]})
                if hashlib.sha256(path.read_bytes()).hexdigest() != result["sha256"]:
                    path.unlink()
                    raise ValueError("Candidate checksum mismatch")
                print(f"Candidate: {path}")
            except Exception as exc:
                result["download_error"] = type(exc).__name__
    complete = len(all_results) == batch["max_paid_edits"] and all(
        result.get("status") == "SUCCESS" and not result.get("download_error")
        and result.get("validation", {}).get("verdict") == "PASS"
        for result in all_results.values())
    report = {"batch_id": batch["batch_id"], "status": "SUCCESS" if complete else "INCOMPLETE",
              "production_approved": False, "results": all_results}
    report.update(usage_summary(all_results.values()))
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Downloaded report: {output / 'report.json'}; {report['status']}")


def monitor(s3, bucket, scenario, scenario_dir, batch):
    root = f"scenarios/{scenario}/runs/{batch['batch_id']}"
    end = time.monotonic() + MAX_POLL_SECONDS
    try:
        while time.monotonic() < end:
            keys = list_keys(s3, bucket, root + "/")
            if root + "/batch-result.json" in keys:
                result = read_json(s3, bucket, root + "/batch-result.json")
                print(f"Runtime batch outcome: {result['status']}")
                break
            finished = [team for team in batch["teams"] if f"{root}/progress/{team}-result.json" in keys]
            active = [team for team in batch["teams"] if f"{root}/progress/{team}-started.json" in keys and team not in finished]
            print(f"[{time.strftime('%H:%M:%S')}] Teams finished: {len(finished)}/{len(batch['teams'])}; active: {', '.join(active) or 'waiting'}", flush=True)
            for team in active:
                child = f"scenarios/{scenario}/runs/{batch['runs'][team]}/items/{team}/"
                child_keys = list_keys(s3, bucket, child)
                states = [f"{scene['id']}: {scene_status(s3, bucket, child + scene['id'] + '/attempts/attempt-1/', child_keys)}"
                          for scene in batch["scenes"]]
                print(f"  {team}: " + " | ".join(states), flush=True)
            time.sleep(POLL_SECONDS)
        else:
            print("Polling time limit reached; batch outcome uncertain. Never restart blindly.")
    except KeyboardInterrupt:
        print("Local polling stopped. Runtime may still be working.")
    except Exception as exc:
        print(f"Polling unavailable: {type(exc).__name__}; Runtime unchanged.")
    print(f"Reattach without generating: --all-teams --batch-id {batch['batch_id']}")
    download_results(s3, bucket, scenario, scenario_dir, batch)


def run_batch(args, invoke, session, bucket, scenario, scenario_dir):
    s3 = session.client("s3")
    if args.batch_id:
        if not re.fullmatch("[0-9a-f]{32}", args.batch_id):
            raise ValueError("Invalid batch ID")
        batch = read_json(s3, bucket, f"scenarios/{scenario}/runs/{args.batch_id}/batch.json")
        validate_response(batch, scenario, args.sport)
        monitor(s3, bucket, scenario, scenario_dir, batch)
        return
    selection = {"operation": "check_batch" if args.check_assets else "prepare_batch",
                 "sport": args.sport, "scenario": args.scenario, "all_teams": True}
    if args.expected_teams is not None:
        selection["expected_teams"] = args.expected_teams
    if args.scene:
        selection["scenes"] = args.scene
    print("Runtime is discovering all teams and preparing the S3 worklist.", flush=True)
    batch = invoke(selection)
    if batch.get("status") != ("CHECKED" if args.check_assets else "READY"):
        raise ValueError(f"Runtime rejected batch: {batch}")
    validate_response(batch, scenario, args.sport, args.expected_teams)
    print(f"Teams: {', '.join(batch['teams'])}")
    print(f"{len(batch['teams'])} teams × {len(batch['scenes'])} scenes = {batch['max_paid_edits']} maximum paid edits.")
    print(f"Up to {batch['max_paid_edits']} additional paid Claude reviews.")
    if args.check_assets:
        print("Runtime check complete. No writes or generation.")
        return
    batch_id = batch["batch_id"]
    if not isinstance(batch_id, str) or not re.fullmatch("[0-9a-f]{32}", batch_id):
        raise ValueError("Invalid batch ID")
    print(f"Batch ID: {batch_id}")
    if input("Proceed with entire batch? [y/N]: ").strip().lower() != "y":
        print("Cancelled; no model calls requested.")
        return
    try:
        result = invoke({"operation": "start_batch", "scenario_id": scenario, "batch_id": batch_id})
        print(f"Runtime start: {result}")
    except Exception as exc:
        print(f"Runtime start uncertain ({type(exc).__name__}). Do not repeat. Reattach with --all-teams --batch-id {batch_id}")
        return
    if result.get("status") not in ("STARTED", "ALREADY_STARTED"):
        print(f"Batch not confirmed started. Inspect S3 before retrying: {batch_id}")
        return
    monitor(s3, bucket, scenario, scenario_dir, batch)
