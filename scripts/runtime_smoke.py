import json
import uuid
import boto3
from botocore.config import Config

def invoke(args):
    client = boto3.client("bedrock-agentcore", region_name=args.region,
                          config=Config(read_timeout=120, retries={"total_max_attempts": 1}))
    result = client.invoke_agent_runtime(agentRuntimeArn=args.runtime_arn,
        runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
        contentType="application/json", accept="application/json",
        payload=json.dumps({"operation": args.probe}).encode())
    with result["response"] as stream:
        print(stream.read().decode())

def invoke_image(session, runtime_arn, run):
    client = session.client("bedrock-agentcore",
                            config=Config(read_timeout=380, retries={"total_max_attempts": 1}))
    response = client.invoke_agent_runtime(agentRuntimeArn=runtime_arn,
        runtimeSessionId=str(uuid.uuid4()), qualifier="DEFAULT",
        contentType="application/json", accept="application/json",
        payload=json.dumps({"operation": "image_smoke", "run_id": run}).encode())
    with response["response"] as stream:
        return json.load(stream)
