"""Explicitly authorised three-image Richmond pilot; never automatically retry."""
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

SCENES = ("scene1", "scene2", "scene3")


def monitor_progress(session, bucket, root, stop):
    """Read-only progress; never initiate or retry image generation."""
    s3 = session.client("s3", config=Config(connect_timeout=3, read_timeout=5,
                        retries={"total_max_attempts": 1}))
    started = time.monotonic()
    while not stop.is_set():
        try:
            states = []
            for scene in SCENES:
                base = f"{root}/items/richmond/{scene}/attempts/attempt-1/"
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
    p.add_argument("--runtime-arn", required=True)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--input-dir", type=Path, default=Path("scenarios/pilot/input"))
    p.add_argument("--reference", type=Path, default=Path("references/afl/richmond/kit.png"))
    args = p.parse_args()
    originals = {s: args.input_dir / f"{s}-start-masked.png" for s in SCENES}
    for path in [*originals.values(), args.reference]:
        if not path.is_file() or path.suffix.lower() != ".png":
            p.error(f"Missing PNG: {path}")
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    prefix = f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"
    if not args.runtime_arn.startswith(prefix):
        p.error("Runtime ARN must identify this account's AFL template agent")
    bucket = f"afl-template-agent-{account}-{args.region}"
    run = uuid.uuid4().hex
    root = f"scenarios/pilot/runs/{run}"
    print(f"Account {account}; Richmond pilot; up to three paid edits; run {run}")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        return
    s3 = session.client("s3")
    def upload(path, key):
        data = path.read_bytes()
        response = s3.put_object(Bucket=bucket, Key=key, Body=data,
                                 ContentType="image/png", IfNoneMatch="*")
        return {"key": key, "version_id": response["VersionId"],
                "sha256": hashlib.sha256(data).hexdigest()}
    kit = upload(args.reference, f"references/afl/richmond/pilot/{run}/kit.png")
    items = {s: {"original": upload(path, f"scenarios/pilot/input/{run}/{s}.png"),
                 "references": [kit], "allowed_attempts": ["attempt-1"]}
             for s, path in originals.items()}
    manifest = {"scenario_id": "pilot", "run_id": run, "items": {"richmond": items}}
    s3.put_object(Bucket=bucket, Key=root + "/manifest.json",
                  Body=json.dumps(manifest).encode(), ContentType="application/json",
                  IfNoneMatch="*")
    print("Invoking AgentCore Runtime via AWS API. Runtime calls Gateway MCP sequentially.")
    print("Do not retry an uncertain run.")
    client = session.client("bedrock-agentcore", config=Config(
        read_timeout=1100, retries={"total_max_attempts": 1}))
    stop = threading.Event()
    monitor = threading.Thread(target=monitor_progress, args=(session, bucket, root, stop), daemon=True)
    monitor.start()
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
            contentType="application/json", accept="application/json",
            payload=json.dumps({"operation": "generate_team_set", "run_id": run,
                "scenario_id": "pilot", "team_id": "richmond"}).encode())
        with response["response"] as stream:
            print("Runtime response:", stream.read().decode())
    except Exception as exc:
        print("Runtime outcome uncertain:", type(exc).__name__)
    finally:
        stop.set()
        monitor.join(timeout=1)
    output = Path("scenarios/pilot/output") / run / "richmond"
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    known = 0
    for scene in SCENES:
        base = f"{root}/items/richmond/{scene}/attempts/attempt-1"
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
            path = output / f"{scene}-start-masked.png"
            try:
                s3.download_file(bucket, result["candidate_key"], str(path),
                                 ExtraArgs={"VersionId": result["version_id"]})
                if hashlib.sha256(path.read_bytes()).hexdigest() != result["sha256"]:
                    path.unlink()
                    raise ValueError("Candidate checksum mismatch")
                print(f"Candidate: {path}")
            except Exception as exc:
                result["download_error"] = type(exc).__name__
    complete = all(results[s].get("status") == "SUCCESS" and
                   not results[s].get("download_error") for s in SCENES)
    report = {"run_id": run, "status": "SUCCESS" if complete else "INCOMPLETE",
              "results": results, "known_usage_totals": totals,
              "scenes_with_known_usage": known, "production_approved": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("Candidates only: no visual approval, production export or automatic retry.")
    if not complete:
        print(f"Inspect S3 run {run} before any further paid requests.")


if __name__ == "__main__":
    main()
