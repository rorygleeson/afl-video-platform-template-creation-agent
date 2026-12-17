"""Request a Claude-only review of the existing three-scene Richmond pilot."""
import argparse
import json
import re
import uuid
import boto3
from botocore.config import Config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-arn", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{32}", args.run_id):
        parser.error("Invalid run ID")
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    if not args.runtime_arn.startswith(f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"):
        parser.error("Invalid Runtime ARN")
    print("Review the existing pilot: up to three paid Claude calls; no OpenAI edits.")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        return
    client = session.client("bedrock-agentcore", config=Config(read_timeout=660,
                            retries={"total_max_attempts": 1}))
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
            contentType="application/json", accept="application/json",
            payload=json.dumps({"operation": "validate_pilot", "run_id": args.run_id}).encode())
        with response["response"] as stream:
            print(json.dumps(json.load(stream), indent=2))
    except Exception as exc:
        print(f"Review outcome uncertain: {type(exc).__name__}. Inspect S3 validation records; do not retry blindly.")


if __name__ == "__main__":
    main()
