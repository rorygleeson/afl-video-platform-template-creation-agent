"""Explicit Claude-only diagnostic for one existing inconclusive candidate."""
import argparse
import json
import re
import uuid
import boto3
from botocore.config import Config
from tools.scenario_config import storage_id, identifier, ATTEMPTS, MAX_REVIEW_CALLS


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime-arn", required=True)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--sport", required=True)
    p.add_argument("--scenario", required=True)
    p.add_argument("--team", required=True)
    p.add_argument("--scene", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--attempt", choices=ATTEMPTS, default=ATTEMPTS[0])
    a = p.parse_args()
    try:
        scenario, team, scene = storage_id(a.sport, a.scenario), identifier(a.team), identifier(a.scene)
        if not re.fullmatch("[0-9a-f]{32}", a.run_id):
            raise ValueError("Invalid child run ID")
    except ValueError as exc:
        p.error(str(exc))
    session = boto3.Session(region_name=a.region)
    account = session.client("sts").get_caller_identity()["Account"]
    if not a.runtime_arn.startswith(f"arn:aws:bedrock-agentcore:{a.region}:{account}:runtime/afl_template_agent-"):
        p.error("Invalid Runtime ARN")
    recheck = uuid.uuid4().hex
    key = (f"scenarios/{scenario}/runs/{a.run_id}/items/{team}/{scene}/attempts/{a.attempt}"
           f"/rechecks/{recheck}/validation.json")
    print(f"Existing {team}/{scene}/{a.attempt}; up to {MAX_REVIEW_CALLS} paid Claude calls; zero OpenAI edits.")
    print(f"Recheck ID: {recheck}")
    print(f"Diagnostic: s3://afl-template-agent-{account}-{a.region}/{key}")
    if input("Proceed? [y/N]: ").strip().lower() != "y":
        return
    client = session.client("bedrock-agentcore", config=Config(
        read_timeout=450, retries={"total_max_attempts": 1}))
    try:
        response = client.invoke_agent_runtime(agentRuntimeArn=a.runtime_arn,
            runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT", contentType="application/json",
            accept="application/json", payload=json.dumps({"operation": "reverify_candidate",
                "scenario_id": scenario, "run_id": a.run_id, "team_id": team, "scene_id": scene,
                "attempt_id": a.attempt, "recheck_id": recheck}).encode())
        with response["response"] as stream:
            print(json.dumps(json.load(stream), indent=2))
    except Exception as exc:
        print(f"Recheck outcome uncertain: {type(exc).__name__}. Inspect the S3 diagnostic path. Do not rerun blindly.")


if __name__ == "__main__":
    main()
