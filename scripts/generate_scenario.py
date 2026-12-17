"""Generate a configured scenario for one team; never retry uncertain edits."""
import argparse
import hashlib
import json
from pathlib import Path
import uuid
import threading
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from tools.scenario_config import load_config, storage_id, identifier, digest, MAX_SCENES
from tools.master_assets import master_keys, pin_png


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
    p.add_argument("--runtime-arn")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--sport", required=True)
    p.add_argument("--scenario", required=True)
    p.add_argument("--team", required=True)
    p.add_argument("--scene", action="append", help="Select scene(s); repeat for a batch")
    p.add_argument("--config-dir", type=Path, default=Path("config"))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Show configuration and expected S3 keys with no AWS calls")
    mode.add_argument("--check-assets", action="store_true", help="Read and verify S3 master versions; no image edits")
    args = p.parse_args()
    try:
        team = identifier(args.team)
        scenario = storage_id(args.sport, args.scenario)
        config = load_config(args.config_dir, args.sport, args.scenario)
        scenes = args.scene or list(config)
        if len(set(scenes)) != len(scenes) or not 1 <= len(scenes) <= MAX_SCENES or not set(scenes) <= set(config):
            raise ValueError(f"Select 1 to {MAX_SCENES} distinct configured scenes")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        p.error(str(exc))
    scenario_dir = Path("scenarios") / args.sport / args.scenario
    kit_key, original_keys = master_keys(args.sport, scenario, team, config, scenes)
    print(f"Sport {args.sport}; scenario {args.scenario}; team {team}; scenes {', '.join(scenes)}")
    print(f"Up to {len(scenes)} paid edits; master kit {kit_key}")
    for key in original_keys.values():
        print(f"Master scene: {key}")
    if args.plan:
        print("Plan only. S3 availability not checked. No AWS calls or paid edits.")
        return
    if not args.runtime_arn and not args.check_assets:
        p.error("--runtime-arn is required for generation")
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    prefix = f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"
    if args.runtime_arn and not args.runtime_arn.startswith(prefix):
        p.error("Runtime ARN must identify this account's AFL template agent")
    bucket = f"afl-template-agent-{account}-{args.region}"
    s3 = session.client("s3")
    try:
        kit = pin_png(s3, bucket, kit_key)
        originals = {scene: pin_png(s3, bucket, key) for scene, key in original_keys.items()}
    except (ValueError, ClientError) as exc:
        p.error(f"Master asset check failed: {exc}")
    for asset in [kit, *originals.values()]:
        print(f"Verified: {asset['key']} (version {asset['version_id']})")
    if args.check_assets:
        print("Master assets verified. No generation or writes performed.")
        return
    run = uuid.uuid4().hex
    root = f"scenarios/{scenario}/runs/{run}"
    print(f"Account {account}; up to {len(scenes)} paid edits; run {run}")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        return
    items = {s: {"original": pointer,
                 "references": [kit], "allowed_attempts": ["attempt-1"],
                 "prompt_layers": config[s]["prompt_layers"],
                 "prompt_sha256": digest(config[s]["prompt_layers"])}
             for s, pointer in originals.items()}
    manifest = {"schema_version": 2, "scenario_id": scenario, "scenario_name": args.scenario,
                "sport": args.sport, "run_id": run, "scene_order": scenes, "items": {team: items}}
    s3.put_object(Bucket=bucket, Key=root + "/manifest.json",
                  Body=json.dumps(manifest).encode(), ContentType="application/json",
                  IfNoneMatch="*")
    print("Invoking AgentCore Runtime via AWS API. Runtime calls Gateway MCP sequentially.")
    print("Do not retry an uncertain run.")
    client = session.client("bedrock-agentcore", config=Config(
        read_timeout=330 * len(scenes) + 120, retries={"total_max_attempts": 1}))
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
            path = output / config[scene]["filename"]
            try:
                if (result.get("candidate_key") != base + "/candidate.png"
                        or not result.get("version_id")
                        or result.get("prompt_sha256") != items[scene]["prompt_sha256"]):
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
                   not results[s].get("download_error") for s in scenes)
    report = {"run_id": run, "sport": args.sport, "scenario": args.scenario, "team": team,
              "prompt_sha256": {s: items[s]["prompt_sha256"] for s in scenes}, "status": "SUCCESS" if complete else "INCOMPLETE",
              "results": results, "known_usage_totals": totals,
              "scenes_with_known_usage": known, "production_approved": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("Candidates only: no visual approval, production export or automatic retry.")
    if not complete:
        print(f"Inspect S3 run {run} before any further paid requests.")


if __name__ == "__main__":
    main()

