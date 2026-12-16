"""One explicitly authorised paid Lambda image test; laptop needs boto3 only."""
import argparse
import hashlib
import json
from pathlib import Path
import uuid

import boto3
from botocore.config import Config


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "runtime":
        p = argparse.ArgumentParser()
        p.add_argument("operation")
        p.add_argument("--runtime-arn", required=True)
        p.add_argument("--region", default="us-east-1")
        p.add_argument("--probe", choices=["health", "claude", "discover"], required=True)
        from scripts.runtime_smoke import invoke
        invoke(p.parse_args())
        return
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=["image"])
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--runtime-arn", help="Route the one-image test through Runtime and MCP instead of direct Lambda")
    p.add_argument("--team", choices=["richmond"], default="richmond")
    p.add_argument("--scene", choices=["scene1"], default="scene1")
    p.add_argument("--original", required=True, type=Path)
    p.add_argument("--reference", required=True, action="append", type=Path)
    args = p.parse_args()
    assets = [args.original, *args.reference]
    if any(not x.is_file() or x.suffix.lower() != ".png" for x in assets):
        p.error("Provide existing PNG files")
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"afl-template-agent-{account}-{args.region}"
    scenario, run = "smoke-test", uuid.uuid4().hex
    print(f"Account {account}; one paid image edit; run {run}")
    if args.runtime_arn:
        prefix = f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"
        if not args.runtime_arn.startswith(prefix):
            p.error("Runtime ARN must identify this account\u2019s AFL template agent")
        print("Route: Runtime -> Gateway MCP -> Lambda")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        return
    s3 = session.client("s3")
    def upload(path, key):
        data = path.read_bytes()
        result = s3.put_object(Bucket=bucket, Key=key, Body=data,
                               ContentType="image/png", IfNoneMatch="*")
        return {"key": key, "version_id": result["VersionId"],
                "sha256": hashlib.sha256(data).hexdigest()}
    original = upload(args.original, f"scenarios/{scenario}/input/{run}/scene1.png")
    references = [upload(path, f"references/afl/{args.team}/smoke/{run}/kit-{i}.png")
                  for i, path in enumerate(args.reference, 1)]
    manifest = {"scenario_id": scenario, "run_id": run,
                "items": {args.team: {args.scene: {"original": original,
                    "references": references, "allowed_attempts": ["attempt-1"]}}}}
    root = f"scenarios/{scenario}/runs/{run}"
    s3.put_object(Bucket=bucket, Key=root + "/manifest.json",
                  Body=json.dumps(manifest).encode(), ContentType="application/json",
                  IfNoneMatch="*")
    event = {"scenario_id": scenario, "run_id": run, "team_id": args.team,
             "scene_id": args.scene, "attempt_id": "attempt-1",
             "editing_instructions": "Match the approved Richmond kit reference."}
    if args.runtime_arn:
        from scripts.runtime_smoke import invoke_image
        from botocore.exceptions import ClientError
        print("Invoking AgentCore Runtime via AWS API.")
        print("Runtime will invoke the image editing tool via Gateway using MCP.")
        print("Do not retry an uncertain run.")
        try:
            envelope = invoke_image(session, args.runtime_arn, run)
            print("Runtime response:", json.dumps(envelope, indent=2))
        except Exception as exc:
            print("Runtime invocation outcome uncertain:", type(exc).__name__)
        # S3 is the authoritative attempt record, not the MCP response wrapper.
        key = root + "/items/richmond/scene1/attempts/attempt-1/result.json"
        try:
            with s3.get_object(Bucket=bucket, Key=key)["Body"] as body:
                result = json.load(body)
        except ClientError as exc:
            print(f"No readable attempt result ({exc.response['Error']['Code']}); inspect run {run}. Do not retry blindly.")
            return
    else:
        client = session.client("lambda", config=Config(read_timeout=320,
                                retries={"total_max_attempts": 1}))
        print("Invoking Lambda. Do not repeat this test on an uncertain result.")
        response = client.invoke(FunctionName="afl-template-image-editor",
                                 InvocationType="RequestResponse",
                                 Payload=json.dumps(event).encode())
        with response["Payload"] as payload:
            result = json.load(payload)
        if response.get("FunctionError"):
            raise RuntimeError(f"Lambda failed; inspect CloudWatch and S3 run {run}")
    print(json.dumps(result, indent=2))
    if result["status"] == "SUCCESS":
        path = Path("scenarios/smoke-test/output") / run / "candidate.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(bucket, result["candidate_key"], str(path),
                         ExtraArgs={"VersionId": result["version_id"]})
        print(f"Candidate: {path}")
        if (result["width"], result["height"]) != (1080, 1920):
            print("Resolution not yet compatible with production; inspection only.")
    else:
        print(f"Review run {run} before submitting another paid request.")


if __name__ == "__main__":
    main()
