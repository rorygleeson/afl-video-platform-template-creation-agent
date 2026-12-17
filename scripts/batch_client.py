"""Thin client for an AgentCore background batch; poll/download only after start."""
import hashlib
import json
import re
import time
from tools.scenario_config import identifier, ATTEMPTS, MAX_SCENES, MAX_REVIEW_CALLS
from scripts.review_results import collect_scene, latest_scene_status, usage_summary

POLL_SECONDS = 10
MAX_POLL_SECONDS = 8 * 3600


def read_json(s3, bucket, key):
    with s3.get_object(Bucket=bucket, Key=key)["Body"] as body:
        return json.load(body)


def list_keys(s3, bucket, prefix):
    return {obj["Key"] for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix) for obj in page.get("Contents", [])}


def validate_response(batch, scenario, sport, expected=None, team=None, *, historical=False):
    teams = batch["teams"]
    scenes = batch["scenes"]
    if (batch["scenario_id"] != scenario or batch["sport"] != sport or not teams
            or len(set(teams)) != len(teams) or not 1 <= len(scenes) <= MAX_SCENES
            or len({s["id"] for s in scenes}) != len(scenes)
            or (team is not None and teams != [team])
            or batch["initial_edits"] != len(teams)*len(scenes)
            or batch["max_paid_edits"] != batch["initial_edits"]*len(ATTEMPTS)
            or (not historical and batch.get("max_paid_reviews") != batch["max_paid_edits"]*MAX_REVIEW_CALLS)
            or (expected is not None and len(teams) != expected)):
        raise ValueError("Runtime returned invalid batch scope")
    for team in teams:
        identifier(team)
    for scene in scenes:
        identifier(scene["id"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.png", scene["filename"], re.I):
            raise ValueError("Invalid scene filename")


def download_results(s3, bucket, scenario, scenario_dir, batch, terminal=None):
    output = scenario_dir / "output" / batch["batch_id"]
    output.mkdir(parents=True, exist_ok=True)
    all_results = {}
    for team in batch["teams"]:
        run = batch["runs"][team]
        if not re.fullmatch("[0-9a-f]{32}", run):
            raise ValueError("Invalid child run ID")
        for scene in batch["scenes"]:
            sid = scene["id"]
            prefix = f"scenarios/{scenario}/runs/{run}/items/{team}/{sid}/attempts/"
            result, base = collect_scene(s3, bucket, prefix, scene["prompt_sha256"])
            all_results[f"{team}/{sid}"] = result
            if result.get("status") != "SUCCESS":
                continue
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
    complete = terminal is not None and terminal.get("status") == "SUCCESS" and len(all_results) == batch["initial_edits"] and all(
        result.get("status") == "SUCCESS" and not result.get("download_error")
        and result.get("validation", {}).get("verdict") == "PASS"
        for result in all_results.values())
    report = {"batch_id": batch["batch_id"], "status": "SUCCESS" if complete else "INCOMPLETE",
              "runtime_status": terminal.get("status") if terminal else "UNCONFIRMED",
              "runtime_reason": terminal.get("reason") if terminal else None,
              "production_approved": False, "results": all_results}
    report.update(usage_summary(all_results.values()))
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Downloaded report: {output / 'report.json'}; {report['status']}")


def monitor(s3, bucket, scenario, scenario_dir, batch):
    root = f"scenarios/{scenario}/runs/{batch['batch_id']}"
    end = time.monotonic() + MAX_POLL_SECONDS
    terminal = None
    try:
        while time.monotonic() < end:
            keys = list_keys(s3, bucket, root + "/")
            if root + "/batch-result.json" in keys:
                result = read_json(s3, bucket, root + "/batch-result.json")
                if result.get("batch_id") != batch["batch_id"]:
                    raise ValueError("Batch result identity mismatch")
                terminal = result
                print(f"Runtime batch outcome: {result['status']} {result.get('reason') or ''}")
                break
            if root + "/batch-start.json" not in keys:
                print("No batch start record; no generation confirmed. Inspect before proceeding.")
                break
            finished = [team for team in batch["teams"] if f"{root}/progress/{team}-result.json" in keys]
            active = [team for team in batch["teams"] if f"{root}/progress/{team}-started.json" in keys and team not in finished]
            print(f"[{time.strftime('%H:%M:%S')}] Teams finished: {len(finished)}/{len(batch['teams'])}; active: {', '.join(active) or 'waiting'}", flush=True)
            for team in active:
                child = f"scenarios/{scenario}/runs/{batch['runs'][team]}/items/{team}/"
                child_keys = list_keys(s3, bucket, child)
                states = [f"{scene['id']}: {latest_scene_status(s3, bucket, child + scene['id'] + '/attempts/', child_keys)}"
                          for scene in batch["scenes"]]
                print(f"  {team}: " + " | ".join(states), flush=True)
            time.sleep(POLL_SECONDS)
        else:
            print("Polling time limit reached; batch outcome uncertain. Never restart blindly.")
    except KeyboardInterrupt:
        print("Local polling stopped. Runtime may still be working.")
    except Exception as exc:
        print(f"Polling unavailable: {type(exc).__name__}; Runtime unchanged.")
    print(f"Reattach without generating: --batch-id {batch['batch_id']}")
    download_results(s3, bucket, scenario, scenario_dir, batch, terminal)


def run_batch(args, invoke, session, bucket, scenario, scenario_dir):
    s3 = session.client("s3")
    if args.batch_id:
        if not re.fullmatch("[0-9a-f]{32}", args.batch_id):
            raise ValueError("Invalid batch ID")
        batch = read_json(s3, bucket, f"scenarios/{scenario}/runs/{args.batch_id}/batch.json")
        validate_response(batch, scenario, args.sport, team=args.team, historical=True)
        if batch.get("batch_id") != args.batch_id:
            raise ValueError("Batch identity mismatch")
        monitor(s3, bucket, scenario, scenario_dir, batch)
        return
    selection = {"operation": "check_batch" if args.check_assets else "prepare_batch",
                 "sport": args.sport, "scenario": args.scenario}
    if args.team:
        selection["team_id"] = args.team
    else:
        selection["all_teams"] = True
    if args.expected_teams is not None:
        selection["expected_teams"] = args.expected_teams
    if args.scene:
        selection["scenes"] = args.scene
    print("Runtime is checking selected teams and preparing the S3 worklist.", flush=True)
    batch = invoke(selection)
    if batch.get("status") != ("CHECKED" if args.check_assets else "READY"):
        raise ValueError(f"Runtime rejected batch: {batch}")
    validate_response(batch, scenario, args.sport, args.expected_teams, team=args.team)
    if args.scene and [s["id"] for s in batch["scenes"]] != args.scene:
        raise ValueError("Runtime returned unexpected scenes")
    for asset in batch.get("master_assets", []):
        print(f"Verified by Runtime: {asset['key']} (version {asset['version_id']})")
    print(f"Teams: {', '.join(batch['teams'])}")
    print(f"{len(batch['teams'])} teams × {len(batch['scenes'])} scenes = {batch['initial_edits']} initial edits; maximum {batch['max_paid_edits']} paid edits including corrections.")
    print(f"Up to {batch['max_paid_reviews']} paid Claude calls (one response-format retry per candidate at most).")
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
        print(f"Runtime start uncertain ({type(exc).__name__}). Do not repeat. Reattach with --batch-id {batch_id}")
        return
    if result.get("status") not in ("STARTED", "ALREADY_STARTED") or result.get("batch_id") != batch_id:
        print(f"Batch not confirmed started. Inspect S3 before retrying: {batch_id}")
        return
    monitor(s3, bucket, scenario, scenario_dir, batch)
