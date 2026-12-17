"""Submit one or all teams to the same AgentCore background workflow; poll S3."""
import argparse
import json
from pathlib import Path
import uuid

import boto3
from botocore.config import Config

from tools.scenario_config import storage_id, identifier
from scripts.batch_client import run_batch


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime-arn", required=True)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--sport", required=True)
    p.add_argument("--scenario", required=True)
    teams = p.add_mutually_exclusive_group()
    teams.add_argument("--team")
    teams.add_argument("--all-teams", action="store_true")
    p.add_argument("--expected-teams", type=int, help="Reject if discovered master team count differs")
    p.add_argument("--batch-id", help="Reattach to an existing single/all-team batch; read-only")
    p.add_argument("--scene", action="append", help="Select scene(s); repeat for a batch")
    p.add_argument("--plan", "--check-assets", dest="check_assets", action="store_true",
                   help="Ask Runtime to check S3 configuration and master assets; no writes or model calls")
    args = p.parse_args()
    try:
        if args.team:
            identifier(args.team)
        scenario = storage_id(args.sport, args.scenario)
    except ValueError as exc:
        p.error(str(exc))
    if not args.batch_id and not (args.team or args.all_teams):
        p.error("Select --team or --all-teams, or reattach using --batch-id")
    if args.expected_teams is not None and not args.all_teams:
        p.error("--expected-teams requires --all-teams")
    if args.batch_id and (args.check_assets or args.scene or args.expected_teams is not None):
        p.error("--batch-id only reattaches to an existing batch")
    scenario_dir = Path("scenarios") / args.sport / args.scenario
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    prefix = f"arn:aws:bedrock-agentcore:{args.region}:{account}:runtime/afl_template_agent-"
    if not args.runtime_arn.startswith(prefix):
        p.error("Runtime ARN must identify this account's template agent")
    bucket = f"afl-template-agent-{account}-{args.region}"
    # Planning and starting are short requests; never wait synchronously for image edits.
    client = session.client("bedrock-agentcore", config=Config(
        read_timeout=120, retries={"total_max_attempts": 1}))

    def invoke(payload):
        response = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
            contentType="application/json", accept="application/json",
            payload=json.dumps(payload).encode())
        with response["response"] as stream:
            return json.load(stream)

    try:
        run_batch(args, invoke, session, bucket, scenario, scenario_dir)
    except Exception as exc:
        p.error(f"Batch client stopped: {exc}. Never repeat an uncertain batch.")


if __name__ == "__main__":
    main()
